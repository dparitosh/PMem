"""Tracked SPA import contract hosted by the standalone ingestion service."""

from hashlib import sha256
from uuid import UUID

from starlette.concurrency import run_in_threadpool

from backend.eif_platform.request_bodies import ApprovalBody
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from backend.eif_platform.authorization import approval_identity, graph_read_identity
from .router import _ingestion_identity
from .tabular import MAX_UPLOAD_BYTES

router = APIRouter(prefix='/import', tags=['tracked-import'], dependencies=[Depends(_ingestion_identity)])

def _service():
    from backend.Services.unified_data_import import UnifiedDataImportService
    return UnifiedDataImportService

def _status(task_id):
    status = _service().get_status(task_id)
    if not status:
        raise HTTPException(404, 'Import task not found')
    return status

@router.post('/changes', status_code=201)
def create_import_change(request: Request, filename: str = Form('')):
    from . import import_change

    filename = filename.strip()
    if len(filename) > 255:
        raise HTTPException(422, 'Provide a file name of up to 255 characters')
    actor = approval_identity(request, {}, token_env='INGESTION_WRITE_TOKEN')
    return import_change.draft(filename, actor)


def resolve_source_mapping(selection, filename, content):
    """Return the saved mapping, or one detected from this file for "detect"."""
    from backend.Services.import_format_helpers import detect_xml_family
    from .record_mapping import map_file
    from .router import profiles

    if filename.lower().endswith('.xml'):
        family = detect_xml_family(content)
        if family != 'xml':
            raise ValueError(f'This is a {family} file; choose its own source format instead of record mapping')
    if selection == 'detect':
        profile = {'profile_id': None, 'version': None}
    else:
        try:
            profile = profiles.get(selection)
        except KeyError as exc:
            raise HTTPException(404, 'The selected source mapping was not found') from exc
        if not isinstance(profile.get('mapping', {}).get('records'), list):
            raise ValueError('The selected source mapping does not define record types for graph import')
    mapped = map_file(filename, content, profile.get('mapping'))
    return {'profile_id': profile['profile_id'], 'version': profile['version'], 'mapping': mapped['mapping']}


@router.post('/upload')
async def upload(request: Request, change_id: UUID = Form(...), file: UploadFile = File(...),
                 ontology_id: str = Form(''), ontology_mapping: str = Form(''),
                 metadata_exclusion_tags: str = Form(''), source_mapping: str = Form('', max_length=128)):
    from . import import_change

    actor = approval_identity(request, {}, token_env='INGESTION_WRITE_TOKEN')
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, 'Import exceeds configured upload limit')
    if not content:
        raise HTTPException(400, 'File is empty')
    mapping = ontology_mapping
    if ontology_id:
        from backend.Services.ontology_upload_manager import OntologyUploadManager
        metadata = OntologyUploadManager.load_metadata(ontology_id)
        if not metadata:
            raise HTTPException(404, 'Selected ontology was not found')
        mapping = metadata.get('prefix') or ontology_id
    try:
        task_id = str(change_id)
        filename = file.filename or 'source'
        options = {'metadata_exclusion_tags': [tag.strip() for tag in metadata_exclusion_tags.split(',') if tag.strip()]}
        if source_mapping:
            # Freeze the exact mapping so the reviewed change and the load agree.
            options['source_mapping'] = await run_in_threadpool(resolve_source_mapping, source_mapping, filename, content)
        with import_change.store.advisory_lock(task_id) as acquired:
            if acquired is False:
                raise HTTPException(409, 'This import request is busy')
            import_change.bind_source(task_id, actor, filename, sha256(content).hexdigest(), ontology_id, mapping, options)
            if not _service().get_status(task_id):
                await _service().start_import(content, filename, mapping, parse_options=options, task_id=task_id)
        return {'task_id': task_id, 'filename': file.filename, 'ontology_id': ontology_id, 'ontology_mapping': mapping}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

@router.post('/changes/{change_id}/governed-source')
async def stage_governed_source(
    change_id: UUID, request: Request, file: UploadFile = File(...),
    profile: str = Form('auto', max_length=64),
    job_id: str = Form(..., pattern=r'^[a-z][a-z0-9-]{2,62}$'),
    job_version: str = Form(..., pattern=r'^[0-9]+\.[0-9]+\.[0-9]+$', max_length=32),
    source_system: str = Form('', max_length=240),
    configuration_id: str = Form('', pattern=r'^(?:|[0-9a-f]{64})$'),
):
    from .router import _read_bounded_upload

    actor = approval_identity(request, {}, token_env='INGESTION_WRITE_TOKEN')
    return await stage_governed_content(
        str(change_id), actor, file.filename or 'source', await _read_bounded_upload(file),
        profile=profile, job_id=job_id, job_version=job_version,
        source_system=source_system, configuration_id=configuration_id,
    )


async def stage_governed_content(task_id, actor, filename, content, *, profile, job_id, job_version,
                                 source_system='', configuration_id=''):
    from . import import_change
    from .governed_import import governed_import
    import re

    try:
        task_id = str(UUID(task_id))
    except (TypeError, ValueError, AttributeError) as exc:
        raise HTTPException(422, 'Select a valid Change Request') from exc
    if not re.fullmatch(r'[a-z][a-z0-9-]{2,62}', job_id) or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', job_version) or len(job_version) > 32:
        raise HTTPException(422, 'Select a valid workflow and version')
    if configuration_id and not re.fullmatch(r'[0-9a-f]{64}', configuration_id):
        raise HTTPException(422, 'Select a valid configuration')
    record = await run_in_threadpool(import_change.load, task_id)
    change = record['change_request']
    if change['requested_by'] != actor:
        raise HTTPException(403, 'This import request belongs to another requester')
    if change['state'] != 'draft':
        raise HTTPException(409, 'Select a draft import request')
    if len(filename) > 255:
        raise HTTPException(422, 'Provide a file name of up to 255 characters')
    try:
        normalized = await run_in_threadpool(
            governed_import.normalize, filename=filename, content=content, profile=profile, source_system=source_system,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    source_hash = sha256(content).hexdigest()
    scope = {
        'artifact_id': 'sha256:' + source_hash,
        'standard': normalized['standard'], 'profile': normalized['profile'], 'source_system': source_system,
        'batch_sha256': import_change.batch_digest(normalized),
        'job_id': job_id, 'job_version': job_version, 'configuration_id': configuration_id or None,
    }

    def retain_artifact():
        retained = governed_import.retain_source(filename=filename, content=content, normalized=normalized)
        if retained['artifact_id'] != scope['artifact_id']:
            raise RuntimeError('Retained source identity did not match')

    def retain():
        with import_change.store.advisory_lock(task_id) as acquired:
            if acquired is False:
                raise HTTPException(409, 'This import request is busy')
            import_change.bind_source(
                task_id, actor, filename, source_hash, '', '', {},
                governed_scope=scope, retain_source=retain_artifact,
            )
            return import_change.load(task_id)['change_request']

    change = await run_in_threadpool(retain)
    return {'task_id': task_id, 'request_number': change.get('request_number'), 'status': 'staged',
            'source': scope, 'source_summary': normalized['source_summary']}


def stage_schema_set(change_id, actor, filename, content, dependencies, *, name, prefix, description, publish,
                    generation_type='owl', schema_type='schema'):
    from pathlib import PurePosixPath
    from backend.artifact_store import ArtifactStore
    from . import import_change

    try:
        task_id = str(UUID(change_id))
    except (TypeError, ValueError, AttributeError) as exc:
        raise HTTPException(422, 'Select a valid Change Request') from exc
    if not name.strip() or len(name) > 240 or len(prefix) > 120 or len(description) > 4000:
        raise HTTPException(422, 'Enter an ontology name and supported metadata')
    from backend.Services.schema_upload_paths import validate_schema_upload

    if len(filename) > 255:
        raise HTTPException(422, 'Use a root file name of up to 255 characters')
    try:
        dependencies = validate_schema_upload(
            filename, content, dependencies, require_dependencies=generation_type != 'as_is',
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    from backend.Services.unified_data_import import FileFormatDetector

    source_type = FileFormatDetector.detect(filename)
    file_type = source_type.value if source_type else None
    allowed = {'xsd': {'as_is', 'owl', 'shacl', 'both'}, 'xmi': {'owl', 'shacl', 'both'},
               'express': {'owl'}, 'ontology': {'as_is', 'owl'}}
    if generation_type not in allowed.get(file_type, set()) or schema_type not in {'schema', 'instance'}:
        raise HTTPException(422, 'Select a generation mode supported by this source file')
    root = sha256(content).hexdigest()
    files = [(filename, content), *sorted(dependencies.items())]
    members = [{'path': path, 'artifact_id': 'sha256:' + sha256(data).hexdigest(), 'size': len(data)}
               for path, data in files]
    scope = {'members': members, 'ontology_name': name.strip(), 'prefix': prefix, 'description': description,
             'publication_requested': publish, 'generation_type': generation_type,
             'schema_type': schema_type, 'file_type': file_type}

    def retain_artifacts():
        artifacts = ArtifactStore()
        for (path, data), member in zip(files, members):
            result = artifacts.ingest_bytes(data, filename=PurePosixPath(path).name, kind='engineering-schema-source',
                                            provenance={'change_id': task_id, 'schema_relative_path': path})
            if result['artifact_id'] != member['artifact_id']:
                raise RuntimeError('Retained schema source identity did not match')

    with import_change.store.advisory_lock(task_id) as acquired:
        if not acquired:
            raise HTTPException(409, 'This import request is busy')
        import_change.bind_source(task_id, actor, filename, root, '', '', {},
                                  schema_set=scope, retain_source=retain_artifacts)
        change = import_change.load(task_id)['change_request']
    return {'task_id': task_id, 'request_number': change.get('request_number'), 'status': 'staged',
            'source': scope}


@router.get('/status/{task_id}', dependencies=[Depends(graph_read_identity)])
def status(task_id: str):
    return _status(task_id)

@router.get('/preview/{task_id}', dependencies=[Depends(graph_read_identity)])
def preview(task_id: str):
    state = _status(task_id)
    return {'task_id': task_id, 'filename': state.get('filename'), 'status': state.get('status'), **(_service().get_preview(task_id) or {})}

@router.get('/pre-commit/{task_id}', dependencies=[Depends(graph_read_identity)])
def pre_commit(task_id: str):
    state = _status(task_id)
    rows = (_service().get_preview(task_id) or {}).get('row_count', 0)
    task_ok = state.get('status') == 'ready_for_commit' and not state.get('committing') and rows > 0
    try:
        from backend.core.graph import graph
        graph_ok = bool(graph.query('RETURN 1 AS ok'))
    except Exception:
        graph_ok = False
    return {'ready': task_ok and graph_ok, 'reason': '' if task_ok and graph_ok else 'Import must be preview-ready with rows and Neo4j available',
            'checks': {'task': {'ok': task_ok, 'status': state.get('status'), 'rows': rows}, 'neo4j': {'ok': graph_ok}}}

@router.post('/commit/{task_id}')
async def commit(task_id: str, payload: ApprovalBody, request: Request):
    actor = approval_identity(request, payload, token_env='INGESTION_WRITE_TOKEN')
    from . import import_change
    from backend.eif_platform.request_bodies import MergeChangeCommand
    current=import_change.view(task_id)
    return await import_change.command(task_id,MergeChangeCommand(action='execute',expected_revision=current['change_request']['revision'],expected_plan_digest=current['current_plan_digest']),actor)

from backend.eif_platform.request_bodies import MergeChangeCommand

@router.post('/{task_id}/change/submit')
def submit_load_change(task_id: str,payload: ApprovalBody,request: Request):
    from . import import_change
    actor=approval_identity(request,payload,token_env='INGESTION_WRITE_TOKEN')
    return import_change.submit(task_id,actor,'Load retained engineering records')

@router.get('/{task_id}/change',dependencies=[Depends(graph_read_identity)])
def load_change_status(task_id: str):
    from . import import_change
    return import_change.view(task_id)

@router.post('/{task_id}/change')
async def load_change_command(task_id: str,payload: MergeChangeCommand,request: Request):
    from . import import_change
    actor=approval_identity(request,{},token_env='INGESTION_WRITE_TOKEN')
    return await import_change.command(task_id,payload,actor)

@router.post('/cancel/{task_id}')
def cancel(task_id: str):
    state = _status(task_id)
    if state.get('committing'):
        raise HTTPException(409, 'Graph commit is in progress; cancellation cannot undo writes')
    _service().cancel_import(task_id)
    return _status(task_id)


@router.get('/owl/{task_id}/export', dependencies=[Depends(graph_read_identity)])
def export_ontology(task_id: str, format: str = 'ttl'):
    """Export retained task ontology content without generating or publishing it."""
    from fastapi.responses import Response
    import re
    formats = {'ttl': ('turtle', 'text/turtle'), 'rdf': ('xml', 'application/rdf+xml'),
               'owl': ('pretty-xml', 'application/rdf+xml'), 'jsonld': ('json-ld', 'application/ld+json')}
    if format not in formats: raise HTTPException(422, 'Unsupported ontology export format')
    state = _status(task_id)
    content = state.get('owl_ttl')
    if not content:
        from backend.Services.workflow_artifact_service import WorkflowArtifactService
        manifest = WorkflowArtifactService.get_manifest(task_id) or {}
        for artifact in manifest.get('artifacts', []):
            name = artifact.get('path', '')
            if name.startswith('ontology/') and name.endswith('.ttl'):
                path = WorkflowArtifactService.resolve_artifact_path(task_id, name)
                if path and path.is_file():
                    if path.stat().st_size > MAX_UPLOAD_BYTES: raise HTTPException(413, 'Ontology export exceeds configured limit')
                    content = path.read_text(encoding='utf-8')
                    break
    if not isinstance(content, str) or not content.strip(): raise HTTPException(404, 'No retained ontology is available for this task')
    if len(content.encode('utf-8')) > MAX_UPLOAD_BYTES: raise HTTPException(413, 'Ontology export exceeds configured limit')
    if format != 'ttl':
        from rdflib import Graph
        try:
            graph = Graph()
            graph.parse(data=content, format='turtle')
            content = graph.serialize(format=formats[format][0])
        except Exception as exc:
            raise HTTPException(422, 'Retained ontology cannot be serialized in the requested format') from exc
    filename = re.sub(r'[^A-Za-z0-9_.-]', '_', str(state.get('filename') or task_id))[:150]
    return Response(content=content, media_type=formats[format][1],
                    headers={'Content-Disposition': f'attachment; filename="{filename}.{format}"'})
