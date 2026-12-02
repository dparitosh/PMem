"""Opt-in paging and field selection for any JSON GET response.

Agents (and any client) may add these query parameters to a GET:
- `eif_limit`  (1-500): return at most this many items of the response's main list
- `eif_cursor`: opaque cursor from the previous page (`X-EIF-Next-Cursor`)
- `eif_fields`: comma-separated keys to keep in each item (e.g. `id,title,status`)

The main list is the response itself when it is an array, otherwise the largest
top-level array. Paging metadata is returned in headers (`X-EIF-Total-Count`,
`X-EIF-Next-Cursor`) and, for object responses, in `_page`. Without these
parameters responses are unchanged. Routes keep their own `limit`/`cursor`.
"""
from __future__ import annotations

import base64
import json
from urllib.parse import parse_qsl, urlencode

PARAMS = ('eif_limit', 'eif_cursor', 'eif_fields')
MAX_LIMIT = 500


def _cursor(offset: int) -> str:
    return base64.urlsafe_b64encode(f'o:{offset}'.encode()).decode().rstrip('=')


def _offset(cursor: str) -> int:
    try:
        value = base64.urlsafe_b64decode(cursor + '=' * (-len(cursor) % 4)).decode()
        return max(0, int(value.split(':', 1)[1])) if value.startswith('o:') else 0
    except (ValueError, IndexError):
        raise ValueError('eif_cursor is not a cursor issued by this service')


def shape(payload, limit: int | None, offset: int, fields: list[str] | None):
    items, key = (payload, None) if isinstance(payload, list) else (None, None)
    if isinstance(payload, dict):
        candidates = [(len(v), k) for k, v in payload.items() if isinstance(v, list)]
        if candidates:
            key = max(candidates)[1]
            items = payload[key]
    if items is None:
        return payload, None, None
    total = len(items)
    end = total if limit is None else offset + limit
    page = items[offset:end]
    if fields:
        page = [{k: item[k] for k in fields if k in item} if isinstance(item, dict) else item for item in page]
    next_cursor = _cursor(end) if end < total else None
    if key is None:
        return page, total, next_cursor
    shaped = {**payload, key: page, '_page': {'list': key, 'total': total, 'returned': len(page), 'next_cursor': next_cursor}}
    return shaped, total, next_cursor


class ResponseShapingMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope.get('method') != 'GET':
            return await self.app(scope, receive, send)
        query = parse_qsl(scope.get('query_string', b'').decode('latin-1'), keep_blank_values=True)
        options = {k: v for k, v in query if k in PARAMS}
        if not options:
            return await self.app(scope, receive, send)
        from .api_errors import problem
        from types import SimpleNamespace
        request = SimpleNamespace(state=SimpleNamespace(request_id=(scope.get('state') or {}).get('request_id')),
                                  url=SimpleNamespace(path=scope.get('path', '')))
        try:
            limit = int(options['eif_limit']) if 'eif_limit' in options else None
            if limit is not None and not 1 <= limit <= MAX_LIMIT:
                raise ValueError(f'eif_limit must be between 1 and {MAX_LIMIT}')
            offset = _offset(options['eif_cursor']) if options.get('eif_cursor') else 0
            fields = [f.strip() for f in options.get('eif_fields', '').split(',') if f.strip()] or None
        except ValueError as exc:
            response = problem(request, 422, str(exc), errors=[{'field': 'query.eif_limit/eif_cursor', 'reason': str(exc), 'type': 'value_error'}])
            return await response(scope, receive, send)
        inner = {**scope, 'query_string': urlencode([(k, v) for k, v in query if k not in PARAMS]).encode('latin-1')}
        start, chunks = {}, []

        async def capture(message):
            if message['type'] == 'http.response.start':
                start.update(message)
            elif message['type'] == 'http.response.body':
                chunks.append(message.get('body', b''))
                if not message.get('more_body'):
                    await finish()

        async def finish():
            body = b''.join(chunks)
            headers = [(k, v) for k, v in start.get('headers', []) if k.lower() != b'content-length']
            content_type = dict((k.lower(), v) for k, v in headers).get(b'content-type', b'')
            if start.get('status') == 200 and b'json' in content_type:
                try:
                    shaped, total, next_cursor = shape(json.loads(body), limit, offset, fields)
                    body = json.dumps(shaped, separators=(',', ':')).encode('utf-8')
                    if total is not None:
                        headers.append((b'x-eif-total-count', str(total).encode()))
                    if next_cursor:
                        headers.append((b'x-eif-next-cursor', next_cursor.encode()))
                except ValueError:
                    pass
            headers.append((b'content-length', str(len(body)).encode()))
            await send({**start, 'headers': headers})
            await send({'type': 'http.response.body', 'body': body})

        await self.app(inner, receive, capture)


OPENAPI_PARAMETERS = [
    {'name': 'eif_limit', 'in': 'query', 'required': False, 'schema': {'type': 'integer', 'minimum': 1, 'maximum': MAX_LIMIT},
     'description': 'Return at most this many items of the main list (saves context). Next page: X-EIF-Next-Cursor.'},
    {'name': 'eif_cursor', 'in': 'query', 'required': False, 'schema': {'type': 'string'},
     'description': 'Cursor from the previous page header X-EIF-Next-Cursor.'},
    {'name': 'eif_fields', 'in': 'query', 'required': False, 'schema': {'type': 'string'},
     'description': 'Comma-separated item keys to keep, e.g. id,title,status.'},
]
