"""Per-caller request limits and a per-peer circuit breaker.

Rate limits (per service process, sliding one-minute window):
- each agent run (X-EIF-Agent-Run or an agent scope): EIF_AGENT_RATE_LIMIT_PER_MINUTE (default 240)
- each credential otherwise: EIF_CALLER_RATE_LIMIT_PER_MINUTE (default 3000)
Excess requests get 429 RATE_LIMITED with Retry-After. Health, readiness,
OpenAPI and /auth/ endpoints are never limited.

Circuit breaker: after EIF_PEER_BREAKER_FAILURES (default 5) consecutive
transport failures or 502/503/504 responses from one peer, calls to that peer
fail fast for EIF_PEER_BREAKER_COOLDOWN_SECONDS (default 30); one probe is then
allowed through.
"""
from __future__ import annotations

import hashlib
import math
import os
import threading
import time
from collections import deque
from urllib.parse import urlsplit

EXEMPT_PREFIXES = ('/healthz', '/readyz', '/openapi.json', '/docs', '/redoc', '/auth/', '/qos/')


def _limit(name: str, default: int) -> int:
    value = int(os.getenv(name, str(default)))
    if not 1 <= value <= 100000:
        raise ValueError(f'{name} must be between 1 and 100000')
    return value


class SlidingWindow:
    def __init__(self, window: float = 60.0):
        self.window, self.hits, self.lock = window, {}, threading.Lock()

    def allow(self, key: str, maximum: int, now: float | None = None) -> tuple[bool, int]:
        now = time.monotonic() if now is None else now
        with self.lock:
            hits = self.hits.setdefault(key, deque())
            while hits and hits[0] <= now - self.window:
                hits.popleft()
            if len(hits) >= maximum:
                return False, max(1, math.ceil(hits[0] + self.window - now))
            hits.append(now)
            if len(self.hits) > 10000:  # bound memory: drop idle callers
                for stale in [k for k, v in self.hits.items() if not v or v[-1] <= now - self.window][:5000]:
                    self.hits.pop(stale, None)
            return True, 0


class RateLimitMiddleware:
    def __init__(self, app, window: SlidingWindow | None = None):
        self.app, self.window = app, window or SlidingWindow()

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope.get('method') == 'OPTIONS' or scope.get('path', '').startswith(EXEMPT_PREFIXES):
            return await self.app(scope, receive, send)
        from .trace_context import current
        headers = {k.decode('latin-1').lower(): v.decode('latin-1') for k, v in scope.get('headers', [])}
        context = current()
        agent_run = context.agent_run or headers.get('x-eif-agent-run')
        if agent_run:
            key, maximum, who = 'agent:' + agent_run, _limit('EIF_AGENT_RATE_LIMIT_PER_MINUTE', 240), 'this agent run'
        else:
            material = '|'.join(headers.get(h, '') for h in ('authorization', 'x-api-key', 'ocp-apim-subscription-key'))
            key = 'caller:' + hashlib.sha256(material.encode()).hexdigest()[:24]
            maximum, who = _limit('EIF_CALLER_RATE_LIMIT_PER_MINUTE', 3000), 'this credential'
        allowed, retry_after = self.window.allow(key, maximum)
        if allowed:
            return await self.app(scope, receive, send)
        from types import SimpleNamespace
        from .api_errors import problem
        request = SimpleNamespace(state=SimpleNamespace(request_id=(scope.get('state') or {}).get('request_id')),
                                  url=SimpleNamespace(path=scope.get('path', '')))
        response = problem(request, 429, f'Request limit of {maximum} per minute reached for {who}. '
                                         'Wait for Retry-After seconds; if an agent is repeating the same call, stop and re-plan.',
                           headers={'Retry-After': str(retry_after)}, extra={'limit_per_minute': maximum})
        await response(scope, receive, send)


import httpx


class CircuitOpen(httpx.ConnectError):
    """Raised before connecting; callers already handle httpx transport errors."""


class PeerBreaker:
    def __init__(self):
        self.state, self.lock = {}, threading.Lock()

    @staticmethod
    def peer(endpoint: str) -> str:
        parts = urlsplit(endpoint)
        return f'{parts.hostname}:{parts.port or (443 if parts.scheme == "https" else 80)}'

    def before(self, endpoint: str) -> None:
        peer, now = self.peer(endpoint), time.monotonic()
        with self.lock:
            entry = self.state.get(peer)
            if not entry or entry['open_until'] is None:
                return
            if now < entry['open_until'] or entry['probing']:
                raise CircuitOpen(f'Peer {peer} is failing; calls are paused for up to '
                                  f'{max(1, math.ceil((entry["open_until"] or now) - now))} s. Retry later.')
            entry['probing'] = True

    def record(self, endpoint: str, ok: bool) -> None:
        peer = self.peer(endpoint)
        threshold = _limit('EIF_PEER_BREAKER_FAILURES', 5)
        cooldown = _limit('EIF_PEER_BREAKER_COOLDOWN_SECONDS', 30)
        with self.lock:
            entry = self.state.setdefault(peer, {'failures': 0, 'open_until': None, 'probing': False})
            entry['probing'] = False
            if ok:
                entry.update(failures=0, open_until=None)
                return
            entry['failures'] += 1
            if entry['failures'] >= threshold:
                entry['open_until'] = time.monotonic() + cooldown


BREAKER = PeerBreaker()
