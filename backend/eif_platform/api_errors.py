"""One machine-readable error contract (RFC 9457 problem details) for every EIF service.

`detail` keeps its former value so existing clients keep working. Agents should read
`code`, `retryable`, `errors` and `request_id`.
"""
from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

PROBLEM_TYPE = 'https://eif-dt.example/errors/'
CODES = {
    400: ('BAD_REQUEST', 'Bad request'), 401: ('AUTHENTICATION_REQUIRED', 'Authentication required'),
    403: ('FORBIDDEN', 'Access denied'), 404: ('NOT_FOUND', 'Resource not found'),
    405: ('METHOD_NOT_ALLOWED', 'Method not allowed'), 409: ('CONFLICT', 'Conflict with current state'),
    410: ('GONE', 'Resource no longer available'), 412: ('PRECONDITION_FAILED', 'Precondition failed'),
    413: ('PAYLOAD_TOO_LARGE', 'Request body too large'), 415: ('UNSUPPORTED_MEDIA_TYPE', 'Unsupported media type'),
    422: ('VALIDATION_ERROR', 'Request validation failed'), 423: ('LOCKED', 'Resource is locked'),
    428: ('PRECONDITION_REQUIRED', 'Precondition required'), 429: ('RATE_LIMITED', 'Too many requests'),
    500: ('INTERNAL_ERROR', 'Internal service error'), 502: ('UPSTREAM_ERROR', 'Upstream service error'),
    503: ('SERVICE_UNAVAILABLE', 'Service unavailable'), 504: ('UPSTREAM_TIMEOUT', 'Upstream timeout'),
}
RETRYABLE = {408, 409, 423, 425, 429, 502, 503, 504}
MEDIA_TYPE = 'application/problem+json'


def problem(request: Request | None, status: int, detail, *, code: str | None = None, errors=None,
            headers: dict | None = None, extra: dict | None = None) -> JSONResponse:
    default_code, title = CODES.get(status, (f'HTTP_{status}', 'Request failed'))
    request_id = getattr(getattr(request, 'state', None), 'request_id', None) if request is not None else None
    body = {'type': PROBLEM_TYPE + (code or default_code).lower().replace('_', '-'), 'title': title,
            'status': status, 'code': code or default_code, 'detail': detail,
            'retryable': status in RETRYABLE, 'request_id': request_id}
    if request is not None:
        body['instance'] = request.url.path
    if errors:
        body['errors'] = errors
    if extra:
        body.update(extra)
    return JSONResponse(status_code=status, content=body, headers=headers, media_type=MEDIA_TYPE)


def field_errors(raw) -> list[dict]:
    """Pydantic errors as {field, reason, type}; never echo submitted values (they may be secrets)."""
    out = []
    for item in raw or []:
        loc = [str(part) for part in item.get('loc', ()) if part != 'body'] or ['body']
        out.append({'field': '.'.join(loc), 'reason': str(item.get('msg', 'invalid value')), 'type': item.get('type')})
    return out


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        detail = exc.detail
        code = None
        if isinstance(detail, dict) and isinstance(detail.get('code'), str):
            code = detail['code']
        headers = dict(exc.headers or {})
        if exc.status_code == 401:
            headers.setdefault('WWW-Authenticate', 'Bearer')
        return problem(request, exc.status_code, detail, code=code, headers=headers or None)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        errors = field_errors(exc.errors())
        # `detail` keeps FastAPI's list shape minus submitted input values.
        legacy = [{k: v for k, v in item.items() if k not in ('input', 'ctx', 'url')} for item in exc.errors()]
        return problem(request, 422, legacy, errors=errors)

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        logging.getLogger(__name__).exception('Unhandled API failure; request_id=%s',
                                              getattr(request.state, 'request_id', None))
        return problem(request, 500, 'Internal service error; inspect service logs using the request ID')
