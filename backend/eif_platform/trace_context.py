"""Correlation and initiator context carried across EIF service calls.

Inbound: RequestIdMiddleware sets the context from X-Request-ID, traceparent,
X-EIF-Initiator and X-EIF-Agent-Run (validated). Agent runners wrap tool
execution in `agent_scope(run_id)`.
Outbound: `outbound_headers()` is merged into every peer call through
network.operation_headers(), so one request ID follows the work across services
and every log line says whether a person or an agent started it.
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace

INITIATORS = {'human', 'agent', 'system', 'unspecified'}
ID_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}')
TRACEPARENT_RE = re.compile(r'[0-9a-f]{2}-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}')


@dataclass(frozen=True)
class TraceContext:
    request_id: str | None = None
    initiator: str = 'unspecified'
    agent_run: str | None = None
    traceparent: str | None = None


_current: ContextVar[TraceContext] = ContextVar('eif_trace', default=TraceContext())


def current() -> TraceContext:
    return _current.get()


def valid_id(value: str | None) -> str | None:
    return value if value and ID_RE.fullmatch(value) else None


def from_headers(headers, request_id: str) -> TraceContext:
    initiator = (headers.get('x-eif-initiator') or '').strip().lower()
    agent_run = valid_id(headers.get('x-eif-agent-run'))
    if initiator not in INITIATORS:
        authorization = headers.get('authorization') or ''
        # Browser sessions are delegated to a signed-in person.
        initiator = 'agent' if agent_run else 'human' if authorization.startswith(('Bearer eif_session_', 'Bearer depo_session_')) else 'unspecified'
    traceparent = (headers.get('traceparent') or '').strip().lower()
    return TraceContext(request_id=request_id, initiator=initiator, agent_run=agent_run,
                        traceparent=traceparent if TRACEPARENT_RE.fullmatch(traceparent) else None)


@contextmanager
def trace_scope(context: TraceContext):
    token = _current.set(context)
    try:
        yield context
    finally:
        _current.reset(token)


@contextmanager
def agent_scope(run_id: str):
    """Mark every downstream call made inside an agent run as agent-initiated."""
    with trace_scope(replace(current(), initiator='agent', agent_run=valid_id(str(run_id)) or current().agent_run)) as context:
        yield context


def outbound_headers() -> dict[str, str]:
    context = current()
    headers = {} if context.initiator == 'unspecified' else {'X-EIF-Initiator': context.initiator}
    if context.request_id:
        headers['X-Request-ID'] = context.request_id
    if context.agent_run:
        headers['X-EIF-Agent-Run'] = context.agent_run
    if context.traceparent:
        headers['traceparent'] = context.traceparent
    return headers


def log_fields() -> dict[str, str | None]:
    context = current()
    return {'initiator': context.initiator, 'agent_run': context.agent_run}
