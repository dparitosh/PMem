"""Correlation and initiator context carried across EIF service calls.

Inbound: RequestIdMiddleware sets the context from X-Request-ID, traceparent,
X-EIF-Initiator and X-EIF-Agent-Run (validated). Agent runners wrap tool
execution in `agent_scope(run_id)`.
Outbound: `outbound_headers()` is merged into every peer call through
network.operation_headers(), so one request ID follows the work across services
and every log line says whether a person or an agent started it.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace

INITIATORS = {'human', 'agent', 'system', 'unspecified'}
ID_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}')
TRACEPARENT_RE = re.compile(r'[0-9a-f]{2}-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}')


@dataclass(frozen=True)
class TraceContext:
    request_id: str | None = None
    initiator: str = 'unspecified'
    agent_run: str | None = None
    traceparent: str | None = None
    # Signed statement of the person an agent run acts for: {actor, profiles, run, exp}.
    on_behalf: dict | None = None
    # Per-request mutable state shared with worker threads (credential checks).
    auth: dict = field(default_factory=dict)


_current: ContextVar[TraceContext] = ContextVar('eif_trace', default=TraceContext())


def current() -> TraceContext:
    return _current.get()


def valid_id(value: str | None) -> str | None:
    return value if value and ID_RE.fullmatch(value) else None


def _signing_key() -> bytes | None:
    secret = os.getenv('EIF_DELEGATION_SIGNING_KEY', '').strip() or os.getenv('GRAPH_READ_TOKEN', '').strip()
    return hashlib.sha256(b'eif-delegation-v1|' + secret.encode('utf-8')).digest() if secret else None


def sign_delegation(claims: dict) -> str | None:
    key = _signing_key()
    if not key:
        return None
    body = base64.urlsafe_b64encode(json.dumps(claims, sort_keys=True, separators=(',', ':')).encode()).decode().rstrip('=')
    return body + '.' + hmac.new(key, body.encode(), hashlib.sha256).hexdigest()


class InvalidDelegation(ValueError):
    pass


def verify_delegation(value: str) -> dict | None:
    if not value:
        return None
    key = _signing_key()
    body, _, signature = value.partition('.')
    if not key or not hmac.compare_digest(hmac.new(key, body.encode(), hashlib.sha256).hexdigest(), signature):
        raise InvalidDelegation('Delegation assertion signature is invalid')
    try:
        claims = json.loads(base64.urlsafe_b64decode(body + '=' * (-len(body) % 4)))
    except ValueError:
        raise InvalidDelegation('Delegation assertion is malformed') from None
    if not isinstance(claims, dict) or not isinstance(claims.get('profiles'), list) or not isinstance(claims.get('actor'), str):
        raise InvalidDelegation('Delegation assertion is malformed')
    if float(claims.get('exp', 0)) < time.time():
        raise InvalidDelegation('Delegation assertion has expired')
    return claims


def inbound_credential_digest(headers) -> str | None:
    authorization = headers.get('authorization') or ''
    value = authorization[7:] if authorization.lower().startswith('bearer ') else headers.get('x-api-key') or ''
    return hashlib.sha256(value.encode()).hexdigest() if value else None


def from_headers(headers, request_id: str) -> TraceContext:
    initiator = (headers.get('x-eif-initiator') or '').strip().lower()
    agent_run = valid_id(headers.get('x-eif-agent-run'))
    if initiator not in INITIATORS:
        authorization = headers.get('authorization') or ''
        # Browser sessions are delegated to a signed-in person.
        initiator = 'agent' if agent_run else 'human' if authorization.startswith(('Bearer eif_session_', 'Bearer depo_session_')) else 'unspecified'
    traceparent = (headers.get('traceparent') or '').strip().lower()
    on_behalf = verify_delegation(headers.get('x-eif-on-behalf-of') or '')
    if on_behalf:
        initiator, agent_run = 'agent', agent_run or valid_id(str(on_behalf.get('run') or ''))
    return TraceContext(request_id=request_id, initiator=initiator, agent_run=agent_run,
                        traceparent=traceparent if TRACEPARENT_RE.fullmatch(traceparent) else None,
                        on_behalf=on_behalf, auth={'inbound': inbound_credential_digest(headers)})


@contextmanager
def trace_scope(context: TraceContext):
    token = _current.set(context)
    try:
        yield context
    finally:
        _current.reset(token)


@contextmanager
def agent_scope(run_id: str, on_behalf: dict | None = None, expires_at: float | None = None):
    """Mark every downstream call made inside an agent run as agent-initiated.

    on_behalf: the submitting person's {actor, profiles}. Downstream services then
    refuse any credential profile that person did not hold.
    """
    claims = None
    if on_behalf and isinstance(on_behalf.get('profiles'), list):
        claims = {'actor': str(on_behalf.get('actor', '')), 'profiles': sorted(set(on_behalf['profiles'])),
                  'run': str(run_id), 'exp': expires_at or time.time() + 3600}
    with trace_scope(replace(current(), initiator='agent', agent_run=valid_id(str(run_id)) or current().agent_run,
                             on_behalf=claims or current().on_behalf, auth={})) as context:
        yield context


def submitting_principal() -> dict | None:
    """The verified caller of the current request: {actor, profiles}; recorded on agent runs."""
    principal = current().auth.get('principal')
    return {'actor': principal['actor'], 'profiles': sorted(principal['profiles'])} if principal else None


def record_credential(profile: str, supplied: str, actor: str, profiles: list[str] | None = None) -> None:
    """Called after a credential verifies. Enforces delegation for the inbound caller credential only."""
    context = current()
    if not context.auth.get('inbound') or hashlib.sha256(supplied.encode()).hexdigest() != context.auth['inbound']:
        return  # a server checking its own configured key, not the caller's
    if context.on_behalf is not None and profile not in context.on_behalf['profiles']:
        from fastapi import HTTPException
        raise HTTPException(403, f'This agent run acts for {context.on_behalf["actor"] or "a person"} who does not hold {profile}; '
                                 'the operation is outside the delegated scope')
    principal = context.auth.setdefault('principal', {'actor': actor, 'profiles': set()})
    principal['profiles'].update(profiles or [profile])


def outbound_headers() -> dict[str, str]:
    context = current()
    headers = {} if context.initiator == 'unspecified' else {'X-EIF-Initiator': context.initiator}
    if context.request_id:
        headers['X-Request-ID'] = context.request_id
    if context.agent_run:
        headers['X-EIF-Agent-Run'] = context.agent_run
    if context.traceparent:
        headers['traceparent'] = context.traceparent
    if context.on_behalf:
        signed = sign_delegation(context.on_behalf)
        if signed:
            headers['X-EIF-On-Behalf-Of'] = signed
    return headers


def log_fields() -> dict[str, str | None]:
    context = current()
    return {'initiator': context.initiator, 'agent_run': context.agent_run}
