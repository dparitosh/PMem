"""Human confirmation gate for destructive operations.

1. A person requests a confirmation for one operation and its exact parameters:
   POST /api/v1/admin/confirmations {"operation": "...", "parameters": {...}}
2. The server returns a single-use token valid for EIF_CONFIRMATION_TTL_SECONDS
   (default 300), bound to a digest of operation + parameters.
3. The destructive request sends it as X-EIF-Confirmation. Different parameters,
   reuse, expiry or an agent-initiated call are refused.

Agent-initiated calls (X-EIF-Initiator: agent, or inside an agent run) can never
request or redeem a confirmation: destructive operations stay human-only.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import time

from fastapi import HTTPException, Request

KIND = 'confirmation'
OPERATIONS = {
    'reset-database': 'Delete every node and relationship in the graph and recreate indexes',
    'delete-data': 'Delete graph nodes matching a label, prefix or property in batches',
    'clean-schema': 'Delete all graph data, constraints, indexes and ontology metadata',
    'clear-import-workflows': 'Delete retained import workflow history',
}
log = logging.getLogger(__name__)


def ttl_seconds() -> int:
    value = int(os.getenv('EIF_CONFIRMATION_TTL_SECONDS', '300'))
    if not 30 <= value <= 3600:
        raise ValueError('EIF_CONFIRMATION_TTL_SECONDS must be between 30 and 3600')
    return value


def digest(operation: str, parameters: dict) -> str:
    canonical = json.dumps({'operation': operation, 'parameters': parameters or {}},
                           sort_keys=True, separators=(',', ':'), default=str)
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


class PostgresConfirmationStore:
    def _connect(self):
        from backend.mesh_store import PostgresRegistry
        return PostgresRegistry(KIND)._connect()

    def save(self, token_hash: str, value: dict) -> None:
        with self._connect() as db, db.cursor() as cursor:
            cursor.execute('INSERT INTO eif_runtime_state(kind, key, value, updated_at) VALUES(%s, %s, %s::jsonb, %s)',
                           (KIND, token_hash, json.dumps(value), time.time()))

    def take(self, token_hash: str) -> dict | None:
        """Atomically consume a token (single use)."""
        with self._connect() as db, db.cursor() as cursor:
            cursor.execute('DELETE FROM eif_runtime_state WHERE kind=%s AND key=%s RETURNING value', (KIND, token_hash))
            row = cursor.fetchone()
            return row[0] if row else None


STORE = PostgresConfirmationStore()


def _agent_initiated(request: Request) -> bool:
    from .trace_context import current
    return current().initiator == 'agent' or getattr(request.state, 'initiator', None) == 'agent'


def issue(operation: str, parameters: dict, request: Request, store=None) -> dict:
    if operation not in OPERATIONS:
        raise HTTPException(422, f'Unknown operation; expected one of {sorted(OPERATIONS)}')
    if _agent_initiated(request):
        raise HTTPException(403, 'Destructive operations require a person; agents cannot request confirmations')
    token = 'cfm_' + secrets.token_urlsafe(24)
    expires_at = time.time() + ttl_seconds()
    (store or STORE).save(hashlib.sha256(token.encode()).hexdigest(),
                          {'operation': operation, 'digest': digest(operation, parameters), 'expires_at': expires_at,
                           'request_id': getattr(request.state, 'request_id', None)})
    log.warning(json.dumps({'event': 'destructive_confirmation_issued', 'operation': operation,
                            'request_id': getattr(request.state, 'request_id', None)}))
    return {'confirmation_token': token, 'operation': operation, 'effect': OPERATIONS[operation],
            'parameters': parameters, 'expires_in_seconds': ttl_seconds(),
            'usage': 'Send once as header X-EIF-Confirmation with exactly these parameters.'}


def require_confirmation(operation: str, parameters_from=None, store=None):
    """FastAPI dependency. parameters_from(body_dict, query_dict) -> dict | None (None skips the gate, e.g. dry runs)."""

    async def guard(request: Request) -> None:
        try:
            body = json.loads(await request.body() or b'{}')
        except ValueError:
            body = {}
        body = body if isinstance(body, dict) else {}
        query = dict(request.query_params)
        parameters = parameters_from(body, query) if parameters_from else {**query, **body}
        if parameters is None:
            return
        if _agent_initiated(request):
            raise HTTPException(403, 'Destructive operations require a person; agent-initiated calls are refused')
        token = request.headers.get('x-eif-confirmation', '')
        if not token:
            raise HTTPException(428, f"Human confirmation required: POST /api/v1/admin/confirmations with operation='{operation}' and these parameters, then resend with header X-EIF-Confirmation")
        record = (store or STORE).take(hashlib.sha256(token.encode()).hexdigest())
        if not record or record.get('operation') != operation or record.get('expires_at', 0) < time.time():
            raise HTTPException(403, 'Confirmation token is invalid, expired, already used or for another operation')
        if not hmac.compare_digest(record.get('digest', ''), digest(operation, parameters)):
            raise HTTPException(403, 'Confirmation token was issued for different parameters; request a new one')
        log.warning(json.dumps({'event': 'destructive_operation_confirmed', 'operation': operation,
                                'request_id': getattr(request.state, 'request_id', None),
                                'confirmed_by_request': record.get('request_id')}))

    return guard
