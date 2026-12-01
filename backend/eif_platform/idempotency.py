"""Idempotency-Key support for state-changing requests (POST, PUT, PATCH, DELETE).

A client (or an agent retrying a timed-out call) sends the same `Idempotency-Key`
header with the same body; the operation runs once and later attempts receive
the stored response with `Idempotent-Replayed: true`.

- Keys are scoped to the caller credential (hashed), method and route path.
- Same key with a different body: 422 IDEMPOTENCY_KEY_REUSED.
- Same key while the first attempt is still running: 409 IDEMPOTENCY_IN_PROGRESS (retryable).
- 5xx outcomes are not stored, so the client can retry.
- Records live in eif_runtime_state (kind 'idempotency') for EIF_IDEMPOTENCY_TTL_SECONDS (default 24 h).
- Requests without the header behave exactly as before.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import time
from types import SimpleNamespace

KEY_RE = re.compile(r'^[A-Za-z0-9._:-]{8,128}$')
METHODS = {'POST', 'PUT', 'PATCH', 'DELETE'}
KEPT_HEADERS = {'content-type', 'content-disposition', 'location', 'x-eif-run-id', 'x-eif-run-kind',
                'x-eif-cleanup-id', 'x-session-id', 'x-session-expires-at'}
MAX_STORED_BODY = 1024 * 1024
KIND = 'idempotency'
log = logging.getLogger(__name__)


def ttl_seconds() -> int:
    value = int(os.getenv('EIF_IDEMPOTENCY_TTL_SECONDS', '86400'))
    if not 60 <= value <= 7 * 86400:
        raise ValueError('EIF_IDEMPOTENCY_TTL_SECONDS must be between 60 and 604800')
    return value


def in_progress_seconds() -> int:
    return int(os.getenv('EIF_IDEMPOTENCY_LEASE_SECONDS', '900'))


class PostgresIdempotencyStore:
    """Atomic claim/complete/release on eif_runtime_state."""

    def _connect(self):
        from backend.mesh_store import PostgresRegistry
        return PostgresRegistry(KIND)._connect()

    def claim(self, key: str, fingerprint: str, now: float):
        """Return (claimed, existing_value)."""
        value = json.dumps({'state': 'in_progress', 'fingerprint': fingerprint, 'started_at': now,
                            'expires_at': now + ttl_seconds()})
        with self._connect() as db, db.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO eif_runtime_state(kind, key, value, updated_at) VALUES(%s, %s, %s::jsonb, %s)
                ON CONFLICT(kind, key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                WHERE (eif_runtime_state.value->>'expires_at')::double precision <= %s
                   OR (eif_runtime_state.value->>'state' = 'in_progress'
                       AND (eif_runtime_state.value->>'started_at')::double precision <= %s)
                RETURNING key
                """, (KIND, key, value, now, now, now - in_progress_seconds()))
            if cursor.fetchone():
                return True, None
            cursor.execute('SELECT value FROM eif_runtime_state WHERE kind=%s AND key=%s', (KIND, key))
            row = cursor.fetchone()
            return False, (row[0] if row else None)

    def complete(self, key: str, record: dict) -> None:
        with self._connect() as db, db.cursor() as cursor:
            cursor.execute('UPDATE eif_runtime_state SET value=%s::jsonb, updated_at=%s WHERE kind=%s AND key=%s',
                           (json.dumps(record), time.time(), KIND, key))

    def release(self, key: str) -> None:
        with self._connect() as db, db.cursor() as cursor:
            cursor.execute("DELETE FROM eif_runtime_state WHERE kind=%s AND key=%s AND value->>'state'='in_progress'",
                           (KIND, key))


def _header(scope, name: bytes) -> str:
    for key, value in scope.get('headers', []):
        if key.lower() == name:
            return value.decode('latin-1')
    return ''


def _caller(scope) -> str:
    material = '|'.join(_header(scope, h) for h in (b'authorization', b'x-api-key', b'ocp-apim-subscription-key'))
    return hashlib.sha256(material.encode('utf-8')).hexdigest()[:32]


class IdempotencyMiddleware:
    def __init__(self, app, store=None):
        self.app = app
        self.store = store or PostgresIdempotencyStore()

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope.get('method') not in METHODS:
            return await self.app(scope, receive, send)
        supplied = _header(scope, b'idempotency-key')
        if not supplied:
            return await self.app(scope, receive, send)
        request = SimpleNamespace(state=SimpleNamespace(request_id=(scope.get('state') or {}).get('request_id')),
                                  url=SimpleNamespace(path=scope.get('path', '')))
        if not KEY_RE.fullmatch(supplied):
            return await self._problem(scope, receive, send, request, 400, 'IDEMPOTENCY_KEY_INVALID',
                                       'Idempotency-Key must be 8-128 characters of A-Z a-z 0-9 . _ : -')

        chunks, more = [], True
        while more:
            message = await receive()
            if message['type'] == 'http.disconnect':
                return
            chunks.append(message.get('body', b''))
            more = message.get('more_body', False)
        body = b''.join(chunks)
        fingerprint = hashlib.sha256(scope['method'].encode() + b' ' + scope.get('path', '').encode() + b'\n' + body).hexdigest()
        key = hashlib.sha256(f"{_caller(scope)}|{scope['method']}|{scope.get('path', '')}|{supplied}".encode()).hexdigest()

        try:
            claimed, existing = self.store.claim(key, fingerprint, time.time())
        except Exception:
            log.exception('Idempotency store unavailable')
            return await self._problem(scope, receive, send, request, 503, 'IDEMPOTENCY_STORE_UNAVAILABLE',
                                       'The request was not executed because its Idempotency-Key could not be recorded. Retry later.')
        if not claimed:
            existing = existing or {}
            if existing.get('fingerprint') != fingerprint:
                return await self._problem(scope, receive, send, request, 422, 'IDEMPOTENCY_KEY_REUSED',
                                           'This Idempotency-Key was already used with a different request body. Use a new key for a new operation.')
            if existing.get('state') == 'in_progress':
                return await self._problem(scope, receive, send, request, 409, 'IDEMPOTENCY_IN_PROGRESS',
                                           'The original request with this Idempotency-Key is still running. Retry after a short wait.',
                                           headers={'Retry-After': '2'})
            if existing.get('truncated'):
                return await self._problem(scope, receive, send, request, 409, 'IDEMPOTENCY_ALREADY_COMPLETED',
                                           f"The operation already completed with status {existing.get('status')}; its response was too large to replay.",
                                           extra={'original_status': existing.get('status')})
            headers = [(k.encode('latin-1'), v.encode('latin-1')) for k, v in existing.get('headers', [])]
            headers.append((b'idempotent-replayed', b'true'))
            await send({'type': 'http.response.start', 'status': existing['status'], 'headers': headers})
            await send({'type': 'http.response.body', 'body': base64.b64decode(existing.get('body', ''))})
            return

        replayed = False

        async def replay_receive():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {'type': 'http.request', 'body': body, 'more_body': False}
            return await receive()

        status, kept, captured, size = 500, [], [], 0

        async def capture_send(message):
            nonlocal status, kept, size
            if message['type'] == 'http.response.start':
                status = message['status']
                kept = [(k.decode('latin-1'), v.decode('latin-1')) for k, v in message.get('headers', [])
                        if k.decode('latin-1').lower() in KEPT_HEADERS]
            elif message['type'] == 'http.response.body':
                chunk = message.get('body', b'')
                size += len(chunk)
                if size <= MAX_STORED_BODY:
                    captured.append(chunk)
            await send(message)

        try:
            await self.app(scope, replay_receive, capture_send)
        except BaseException:
            self._safe(self.store.release, key)
            raise
        if status >= 500:
            self._safe(self.store.release, key)
            return
        record = {'state': 'completed', 'fingerprint': fingerprint, 'status': status, 'headers': kept,
                  'completed_at': time.time(), 'expires_at': time.time() + ttl_seconds()}
        if size > MAX_STORED_BODY:
            record['truncated'] = True
        else:
            record['body'] = base64.b64encode(b''.join(captured)).decode('ascii')
        self._safe(self.store.complete, key, record)

    @staticmethod
    def _safe(fn, *args):
        try:
            fn(*args)
        except Exception:
            log.exception('Idempotency record update failed')

    @staticmethod
    async def _problem(scope, receive, send, request, status, code, detail, headers=None, extra=None):
        from .api_errors import problem
        response = problem(request, status, detail, code=code, headers=headers, extra=extra)
        await response(scope, receive, send)
