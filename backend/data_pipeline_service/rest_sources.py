"""Immutable PostgreSQL source registrations and bounded Semantica acquisition.

Acquisition retains records; it does not assert semantic validity or publish.
Outbound credentials are dedicated server environment references, never API keys
from EIF's one-way credential verification table.
"""
import ipaddress
import json
import os
import re
import socket
import time
import subprocess
import sys
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from backend.mesh_store import PostgresRegistry
from backend.artifact_store import ArtifactStore

store = PostgresRegistry('rest_sources')
MAX_BYTES = 2 * 1024 * 1024
FETCH_TIMEOUT_SECONDS = 20
MAX_ODATA_PAGES = 20


def endpoint_url(value, *, enforce_policy=True):
    parts = urlsplit(value)
    if parts.scheme not in {'http', 'https'} or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError('Use an HTTP(S) endpoint without credentials, query string or fragment')
    if parts.port not in (None, 443 if parts.scheme == 'https' else 80):
        raise ValueError('REST sources use the standard HTTP or HTTPS port')
    hosts = {host.strip().lower() for host in os.getenv('EIF_REST_ALLOWED_HOSTS', '').split(',') if host.strip()}
    if enforce_policy and parts.hostname.lower() not in hosts:
        raise ValueError('Endpoint host is not in server EIF_REST_ALLOWED_HOSTS')
    return value


def _openapi_registration(payload, endpoint):
    document=payload.get('openapi_document')
    path=payload.get('openapi_path')
    if document is None and path is None:
        return None
    if not isinstance(document,dict) or not re.match(r'^3\.[01]\.',str(document.get('openapi',''))) or not isinstance(path,str):
        raise ValueError('OpenAPI registration requires a 3.0/3.1 document and selected GET path')
    paths=document.get('paths')
    item=paths.get(path) if isinstance(paths,dict) else None
    operation=item.get('get') if isinstance(item,dict) else None
    if not path.startswith('/') or path.startswith('//') or '{' in path or '}' in path or not isinstance(operation,dict):
        raise ValueError('Choose a resolved GET operation from the OpenAPI document')
    servers=operation.get('servers',item.get('servers',document.get('servers',[])))
    def identity(value):
        parts=urlsplit(value)
        if parts.scheme not in {'http','https'} or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError('OpenAPI servers must use absolute HTTP(S) URLs without credentials')
        return parts.scheme,parts.hostname.lower(),parts.port or (443 if parts.scheme=='https' else 80),parts.path or '/'
    expected=identity(endpoint)
    matches=False
    if isinstance(servers,list):
        for server in servers:
            url=server.get('url') if isinstance(server,dict) else None
            if not isinstance(url,str) or '{' in url or '}' in url:
                continue
            try:
                identity(url)
                matches=matches or identity(url.rstrip('/')+path)==expected
            except ValueError:
                continue
    if not matches:
        raise ValueError('Source endpoint does not match the selected OpenAPI server and operation')
    content=json.dumps(document,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode('utf-8')
    if len(content)>5*1024*1024:
        raise ValueError('OpenAPI JSON must be at most 5 MiB')
    return content,{'version':document['openapi'],'title':str((document.get('info') if isinstance(document.get('info'),dict) else {}).get('title') or '')[:500],
                    'path':path,'method':'GET','operation_id':str(operation.get('operationId') or '')[:500]}


def register(payload, actor):
    allowed = {'source_id', 'name', 'endpoint', 'credential_ref', 'auth_header', 'records_path', 'target_model', 'approval_token', 'approved_by', 'openapi_document', 'openapi_path'}
    if set(payload) - allowed:
        raise ValueError('Unsupported REST source fields')
    if any(not isinstance(value, str) for key,value in payload.items() if key != "openapi_document"):
        raise ValueError('REST source fields must be strings')
    source_id = str(payload.get('source_id', ''))
    if not re.fullmatch(r'[a-z][a-z0-9-]{2,62}', source_id):
        raise ValueError('Source ID must be 3–63 lowercase letters, digits or hyphens')
    record = {key: str(payload.get(key) or '').strip() for key in ('name', 'endpoint', 'credential_ref', 'records_path', 'target_model')}
    if not record['name'] or any(len(value) > 500 for value in record.values()):
        raise ValueError('A source name is required; fields must be at most 500 characters')
    endpoint_url(record['endpoint'], enforce_policy=False)
    if record['credential_ref'] and not re.fullmatch(r'EIF_REST_SECRET_[A-Z0-9_]{1,64}', record['credential_ref']):
        raise ValueError('Use a dedicated EIF_REST_SECRET_ environment reference')
    record['auth_header'] = payload.get('auth_header') or 'Authorization'
    if record['auth_header'] not in {'Authorization', 'X-API-Key', 'api-key'}:
        raise ValueError('Choose Authorization, X-API-Key or api-key authentication header')
    if record['records_path'] and not re.fullmatch(r'[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*', record['records_path']):
        raise ValueError('Records path must be dot-separated object keys, for example data.items')
    imported=_openapi_registration(payload,record['endpoint'])
    if imported:
        content,metadata=imported
        artifact=ArtifactStore().ingest_bytes(content,filename='openapi.json',kind='rest-source-openapi',media_type='application/json',
            provenance={'source_id':source_id,'operation_path':metadata['path'],'registered_by':actor})
        record['openapi']={**metadata,'artifact_id':artifact['artifact_id'],'sha256':artifact['sha256']}
    from .job_definitions import now
    if isinstance(store, PostgresRegistry):
        from backend.depo_platform.resource_identity import identify
        identity=identify('DS','rest',source_id,name=record['name'])
        record.update(source_uuid=identity['object_id'],source_number=identity['number'])
    return store.create(source_id, {**record, 'source_id': source_id, 'created_by': actor, 'created_at': now(), 'kind': 'rest'})


def fetch(source, *, preview=False):
    """Bound DNS, connect and body reads in a killable process on Windows too."""
    return _isolated_fetch(source, preview=preview)


def _worker_command():
    mode = os.getenv('EIF_SERVICE_RUNTIME_MODE', 'shared').strip().lower() or 'shared'
    if mode not in {'shared', 'isolated'}:
        raise ValueError('EIF_SERVICE_RUNTIME_MODE must be shared or isolated')
    executable = sys.executable
    if mode == 'isolated':
        # Reuse the already installed semantic dependency runtime. The pipeline
        # API/worker stays lean; only this bounded, non-persisting child uses it.
        runtime = Path(__file__).resolve().parents[1] / '.dt_venv-ontology'
        candidate = runtime / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        if not candidate.is_file():
            raise ValueError('REST acquisition requires the installed ontology service runtime; run the standard installer')
        executable = str(candidate)
    return [executable, '-m', 'backend.data_pipeline_service.rest_fetch_worker']


def _isolated_fetch(source, *, preview=False):
    from backend.depo_platform.operations import current_operation, remaining_seconds
    context = current_operation()
    timeout = min(FETCH_TIMEOUT_SECONDS, remaining_seconds(context.deadline_at)) if context else FETCH_TIMEOUT_SECONDS
    process = subprocess.Popen(_worker_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, encoding='utf-8', cwd=str(Path(__file__).resolve().parents[2]),
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    try:
        output, _ = process.communicate(json.dumps({'source': source, 'preview': preview}), timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise ValueError('REST acquisition exceeded its absolute time limit') from None
    except BaseException:
        process.kill(); process.communicate()
        raise
    if process.returncode == 124:
        raise ValueError('REST acquisition exceeded its absolute time limit')
    try:
        message = json.loads(next(line[len('EIF_RESULT:'):] for line in reversed(output.splitlines()) if line.startswith('EIF_RESULT:')))
    except (ValueError, StopIteration):
        raise ValueError('REST acquisition worker returned no usable result') from None
    if process.returncode or 'error' in message:
        raise ValueError(message.get('error') or 'REST acquisition failed')
    return message['result']


def _fetch_in_process(source, *, preview=False):
    from backend.depo_platform.semantica_ingestors import load_ingestor
    RESTIngestor = load_ingestor('REST')
    endpoint = endpoint_url(source['endpoint'])  # recheck operator policy on every run
    host = urlsplit(endpoint).hostname
    addresses = socket.getaddrinfo(host, 443 if urlsplit(endpoint).scheme == 'https' else 80, type=socket.SOCK_STREAM)
    for address in addresses:
        ip = ipaddress.ip_address(address[4][0])
        if not ip.is_global:
            raise ValueError('Endpoint resolves to a disallowed network address')
    credential = source.get('credential_ref')
    secret = os.getenv(credential, '') if credential else ''
    if credential and (not secret or '\r' in secret or '\n' in secret):
        raise ValueError('External source credential reference is not configured on this server')
    ingestor = RESTIngestor(config={'timeout': (5, 10), 'max_retries': 0, 'allow_private_ips': False})
    ingestor.session.trust_env = False
    deadline = time.monotonic() + 20

    received_bytes = 0

    def bounded_response(response, *args, **kwargs):
        nonlocal received_bytes
        try:
            if 300 <= response.status_code < 400:
                raise ValueError('REST redirects are disabled; register the final endpoint')
            content = bytearray()
            for chunk in response.iter_content(65536):
                content.extend(chunk)
                received_bytes += len(chunk)
                if received_bytes > MAX_BYTES or time.monotonic() > deadline:
                    raise ValueError('REST response exceeds the 2 MiB or time limit')
            response._content = bytes(content)
            response._content_consumed = True
        finally:
            response.close()
        return response

    try:
        header = source.get('auth_header') or 'Authorization'
        if header not in {'Authorization', 'X-API-Key', 'api-key'}:
            raise ValueError('Invalid source authentication header')
        headers = {header: ('Bearer ' + secret) if header == 'Authorization' else secret} if secret else {}
        registered = urlsplit(endpoint)
        visited = set()
        records = []
        page_url = endpoint
        while page_url:
            if page_url in visited or len(visited) >= MAX_ODATA_PAGES:
                raise ValueError('OData continuation repeated a page or exceeded the page limit')
            if time.monotonic() >= deadline:
                raise ValueError('REST response exceeds the 2 MiB or time limit')
            visited.add(page_url)
            result = ingestor.ingest_endpoint(page_url, method='GET', stream=True,
                headers=headers, hooks={'response': bounded_response})
            data = result.data
            continuation = data.get('@odata.nextLink') if isinstance(data, dict) else None
            page = data
            for key in filter(None, source.get('records_path', '').split('.')):
                if not isinstance(page, dict) or key not in page:
                    raise ValueError('Configured records path is absent from the response')
                page = page[key]
            if not isinstance(page, list) or len(records) + len(page) > 1000 or any(not isinstance(row, dict) for row in page):
                raise ValueError('Response must contain an array of at most 1000 record objects')
            records.extend(page)
            page_url = None
            if continuation is not None:
                if (not isinstance(continuation, str) or not continuation or len(continuation) > 4096
                        or any(char.isspace() or ord(char) < 32 or char == chr(92) for char in continuation)):
                    raise ValueError('Invalid OData continuation URL')
                page_url = urljoin(endpoint, continuation)
                target = urlsplit(page_url)
                if (target.scheme, target.netloc, target.path) != (registered.scheme, registered.netloc, registered.path) or target.fragment:
                    raise ValueError('OData continuation must stay on the registered API endpoint')
        return {'records': records[:10] if preview else records, 'record_count': len(records), 'preview_only': preview}
    except ValueError:
        raise
    except Exception:
        # Provider exceptions can include request headers or response bodies.
        raise ValueError('REST retrieval failed; check endpoint, credentials and server connectivity') from None
    finally:
        ingestor.session.close()


def execute(runner, payload, *, correlation_id):
    source = store.get(str(payload.get('source_id') or ''))
    if not source:
        raise ValueError('Registered REST source was not found')
    result = fetch(source)
    artifact = ArtifactStore().ingest_bytes(json.dumps(result['records'], ensure_ascii=False).encode(),
        filename=source['source_id'] + '.json', kind='rest-source-records', media_type='application/json',
        provenance={'source_id': source['source_id'], 'endpoint': source['endpoint'], 'target_model': source['target_model'], 'correlation_id': correlation_id})
    return {'status': 'completed', 'counts': {'records': result['record_count']},
            'partition_artifacts': {'source': artifact['artifact_id']}, 'source_id': source['source_id'],
            'semantic_validation': 'not_assessed', 'publication': 'not_attempted'}
