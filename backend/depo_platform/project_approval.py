"""Project-scoped approval roles for server-verified token actors."""
import os
from typing import Literal

from fastapi import HTTPException
from backend.depo_platform.credentials import connection

ApprovalRole = Literal['evidence_reviewer', 'release_authorizer', 'rca_reviewer', 'decision_reviewer']
ISSUER = 'eif-credential-actor'
EVENT_REVIEW_ROLES = {'accept': 'evidence_reviewer', 'reject': 'evidence_reviewer', 'authorize': 'release_authorizer'}


def scope():
    return tuple(os.getenv(key, '').strip() for key in ('DEPO_TENANT_ID', 'DEPO_PROJECT_ID'))


def directory():
    organization, project = scope()
    if not all((organization, project)):
        return None
    with connection() as db, db.cursor() as cursor:
        cursor.execute(
            """SELECT m.principal_subject, m.display_name, m.active,
                      ARRAY(SELECT r.approval_role FROM eif_project_approval_roles r
                            WHERE (r.organization_id,r.project_id,r.principal_issuer,r.principal_subject)
                                = (m.organization_id,m.project_id,m.principal_issuer,m.principal_subject)
                            ORDER BY r.approval_role)
               FROM eif_project_members m
               WHERE m.organization_id=%s AND m.project_id=%s AND m.principal_issuer=%s
               ORDER BY m.display_name,m.principal_subject""",
            (organization, project, ISSUER),
        )
        return [
            {'subject': subject, 'display_name': name, 'active': active, 'roles': roles}
            for subject, name, active, roles in cursor.fetchall()
        ]


def save_member(subject, display_name, active, roles, actor):
    if os.getenv('AUTH_MODE', 'token').lower() != 'token':
        raise HTTPException(409, 'Project role assignment requires token authentication with named actors')
    organization, project = scope()
    if not all((organization, project)):
        raise HTTPException(409, 'Configure the deployment organization and project scope')
    if not actor or not subject.strip() or subject != subject.strip() or not display_name.strip():
        raise HTTPException(422, 'Provide a verified administrator, credential actor and display name')
    key = (organization, project, ISSUER, subject)
    with connection() as db, db.transaction(), db.cursor() as cursor:
        cursor.execute(
            """INSERT INTO eif_project_members
               (organization_id,project_id,principal_issuer,principal_subject,display_name,active)
               VALUES (%s,%s,%s,%s,%s,%s)
               ON CONFLICT (organization_id,project_id,principal_issuer,principal_subject)
               DO UPDATE SET display_name=EXCLUDED.display_name,active=EXCLUDED.active""",
            (*key, display_name.strip(), active),
        )
        cursor.execute(
            """DELETE FROM eif_project_approval_roles
               WHERE (organization_id,project_id,principal_issuer,principal_subject)=(%s,%s,%s,%s)
                 AND NOT (approval_role=ANY(%s::text[]))""", (*key, list(roles)),
        )
        if not active:
            cursor.execute(
                """UPDATE eif_project_approval_keys SET expires_at=LEAST(expires_at,now())
                   WHERE (organization_id,project_id,principal_issuer,principal_subject)=(%s,%s,%s,%s)""", key,
            )
        cursor.executemany(
            """INSERT INTO eif_project_approval_roles
               (organization_id,project_id,principal_issuer,principal_subject,approval_role,assigned_by)
               VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            [(*key, role, actor) for role in roles],
        )


def require_role(actor, role, *, required=False):
    members = directory()
    if not members and not required:
        return None
    if os.getenv('AUTH_MODE', 'token').lower() == 'token':
        for member in members or ():
            if member['subject'] == actor and member['active'] and role in member['roles']:
                return member['display_name']
    raise HTTPException(403, 'Your authenticated identity is not assigned to this project approval role')


def issue_key(subject, administrator):
    """Rotate a project member's approval key and return it once."""
    from datetime import datetime, timedelta, timezone
    import secrets
    from .credentials import key_digest

    organization, project = scope()
    if not organization or not project or not administrator or os.getenv('AUTH_MODE', 'token').lower() != 'token':
        raise HTTPException(409, 'Named approval keys require a configured project and token authentication')
    key_id = secrets.token_hex(16)
    token = f'eif_approval_{key_id}.{secrets.token_urlsafe(48)}'
    salt = secrets.token_hex(32)
    expires = datetime.now(timezone.utc) + timedelta(days=30)
    with connection() as db, db.cursor() as cursor:
        cursor.execute(
            """INSERT INTO eif_project_approval_keys
               (organization_id,project_id,principal_issuer,principal_subject,key_id,salt,digest,issued_by,expires_at)
               SELECT organization_id,project_id,principal_issuer,principal_subject,%s,%s,%s,%s,%s
               FROM eif_project_members
               WHERE (organization_id,project_id,principal_issuer,principal_subject)=(%s,%s,%s,%s) AND active
               ON CONFLICT (organization_id,project_id,principal_issuer,principal_subject) DO UPDATE
               SET key_id=EXCLUDED.key_id,salt=EXCLUDED.salt,digest=EXCLUDED.digest,
                   issued_by=EXCLUDED.issued_by,issued_at=now(),expires_at=EXCLUDED.expires_at""",
            (key_id, salt, key_digest(salt, token), administrator, expires, organization, project, ISSUER, subject),
        )
        if not cursor.rowcount:
            raise HTTPException(404, 'Select an active project member')
    return {'approval_key': token, 'expires_at': expires.isoformat()}


def review_actor(request, profile, role):
    """Identify reviewers on approval endpoints without granting service privileges."""
    from .authorization import _request_api_key, approval_identity

    token = _request_api_key(request)
    if not token.startswith('eif_approval_'):
        actor = approval_identity(request, {}, token_env=profile)
        if directory():
            raise HTTPException(403, 'Enter your personal project approval key')
        return actor
    return _personal_actor(token, role)


def ontology_publication_actor(request, action):
    # The service credential is always verified first.
    from .authorization import approval_identity

    actor = approval_identity(request, {}, token_env='ONTOLOGY_APPROVAL_TOKEN')
    personal = request.headers.get('x-api-key', '')
    if action in EVENT_REVIEW_ROLES and personal.startswith('eif_approval_'):
        return _personal_actor(personal, EVENT_REVIEW_ROLES[action])
    return actor


def _personal_actor(token, role):
    import hmac
    import re
    from .credentials import key_digest

    match = re.fullmatch(r'eif_approval_([a-f0-9]{32})\.[A-Za-z0-9_-]{64}', token)
    if not match or os.getenv('AUTH_MODE', 'token').lower() != 'token':
        raise HTTPException(403, 'Invalid project approval key')
    with connection() as db, db.cursor() as cursor:
        cursor.execute(
            """SELECT principal_subject,salt,digest FROM eif_project_approval_keys
               WHERE key_id=%s AND organization_id=%s AND project_id=%s
               AND principal_issuer=%s AND expires_at>now()""", (match[1], *scope(), ISSUER),
        )
        row = cursor.fetchone()
    if not row or not hmac.compare_digest(key_digest(row[1], token), row[2]):
        raise HTTPException(403, 'Invalid or expired project approval key')
    require_role(row[0], role, required=True)
    return row[0]
