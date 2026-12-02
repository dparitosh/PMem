"""OSLC Core error responses: oslc:Error in the requested RDF format on /oslc routes.

JSON callers (and every non-OSLC route) keep the platform problem+json contract.
"""
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response
from rdflib import BNode, Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.eif_platform import api_errors
from .media import negotiate

OSLC = Namespace('http://open-services.net/ns/core#')
EXT = Namespace('urn:depo:oslc:extension:')
FORMATS = {'text/turtle': 'turtle', 'application/rdf+xml': 'xml', 'application/ld+json': 'json-ld'}


def _rdf_media(request: Request):
    if not request.url.path.startswith('/oslc'):
        return None
    media = negotiate(request.headers.get('accept', 'application/json'))
    return media if media in FORMATS else None


def oslc_error(request: Request, status: int, message: str, code: str, headers=None) -> Response:
    media = _rdf_media(request)
    graph = Graph()
    graph.bind('oslc', OSLC); graph.bind('eif_ext', EXT)
    node = BNode()
    graph.add((node, RDF.type, OSLC.Error))
    graph.add((node, OSLC.statusCode, Literal(str(status))))
    graph.add((node, OSLC.message, Literal(message)))
    graph.add((node, EXT.code, Literal(code)))
    request_id = getattr(request.state, 'request_id', None)
    if request_id:
        graph.add((node, EXT.requestId, Literal(request_id)))
    body = graph.serialize(format=FORMATS[media], encoding='utf-8')
    return Response(body, status_code=status, media_type=media,
                    headers={**(headers or {}), 'OSLC-Core-Version': '2.0', 'Vary': 'Accept'})


def install(app: FastAPI) -> None:
    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        if _rdf_media(request):
            code = api_errors.CODES.get(exc.status_code, (f'HTTP_{exc.status_code}', ''))[0]
            headers = dict(exc.headers or {})
            if exc.status_code == 401:
                headers.setdefault('WWW-Authenticate', 'Bearer')
            return oslc_error(request, exc.status_code, str(exc.detail), code, headers)
        return api_errors.problem(request, exc.status_code, exc.detail, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        if _rdf_media(request):
            reasons = '; '.join(f"{e['field']}: {e['reason']}" for e in api_errors.field_errors(exc.errors()))
            return oslc_error(request, 422, 'Request validation failed: ' + reasons, 'VALIDATION_ERROR')
        errors = api_errors.field_errors(exc.errors())
        legacy = [{k: v for k, v in item.items() if k not in ('input', 'ctx', 'url')} for item in exc.errors()]
        return api_errors.problem(request, 422, legacy, errors=errors)
