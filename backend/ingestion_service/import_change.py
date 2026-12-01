"""CR/CO adapter for the retained importer; no alternate graph writer."""
from copy import deepcopy
from uuid import NAMESPACE_URL, uuid4, uuid5
import re
from datetime import datetime,timezone
from fastapi import HTTPException
from backend.mesh_store import PostgresRegistry
from backend.depo_platform.bridge_contract import digest
from backend.depo_platform.change_requests import event, REVIEW_ACTIONS
from backend.depo_platform.approval_matrix import order_valid
from backend.oslc_service.notifications import retain_native_change

store=PostgresRegistry('tracked_import_changes_v1')
SCHEMA='nexus.tracked-import-load.v1'


def service():
    from backend.Services.unified_data_import import UnifiedDataImportService
    return UnifiedDataImportService


def batch_digest(payload):
    from backend.ceim.contract import contract

    return digest({
        'standard': payload.get('standard'),
        'ceim_version': payload.get('ceim_version', contract.version),
        'entities': payload.get('entities', []), 'relationships': payload.get('relationships', []),
    })


def governed_scope(plan):
    return plan.get('source', {}).get('governed_scope')


def schema_scope(plan):
    return plan.get('source', {}).get('schema_set')


def document_scope(plan):
    return plan.get('source', {}).get('document_scope')


def operation(plan):
    if document_scope(plan):
        return 'process_documents'
    if schema_scope(plan):
        return 'register_schema_ontology'
    return 'run_governed_import' if governed_scope(plan) else 'load_retained_import'


def schema_member_paths(scope):
    from backend.artifact_store import ArtifactStore

    store = ArtifactStore()
    try:
        return [(member['path'], store.resolve(member['artifact_id'])[1]) for member in scope['members']]
    except (OSError, ValueError) as exc:
        raise HTTPException(409, 'One or more retained schema files could not be verified') from exc


def governed_snapshot(plan):
    """Verify the retained artifact and freeze the owning service's exact workflow inputs."""
    from backend.artifact_store import ArtifactStore
    from .governed_import import governed_import

    scope = plan['source']['governed_scope']
    try:
        ArtifactStore().resolve(scope['artifact_id'])
    except (OSError, ValueError) as exc:
        raise HTTPException(409, 'The retained governed source could not be verified') from exc
    workflow, configuration = governed_import.review_scope(scope)
    return {**plan, 'workflow_sha256': digest(workflow),
            'configuration_sha256': digest(configuration) if configuration is not None else None}


def snapshot(task_id):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',task_id):raise HTTPException(422,'Invalid import identity')
    record = store.get(task_id)
    retained_plan = ((record or {}).get('change_request') or {}).get('plan', {})
    source = retained_plan.get('source')
    if source and source.get('governed_scope'):
        plan = governed_snapshot(retained_plan)
        return plan, digest(plan)
    if schema_scope(retained_plan):
        schema_member_paths(schema_scope(retained_plan))
        return retained_plan, digest(retained_plan)
    if document_scope(retained_plan):
        from backend.Services.documents_api import verified_document_paths

        verified_document_paths(document_scope(retained_plan))
        return retained_plan, digest(retained_plan)
    task=service()._read_status_task(task_id)
    if not task:raise HTTPException(404,'Import task was not found')
    if task.get('status')!='ready_for_commit' or task.get('committing'):
        raise HTTPException(409,'Import is not ready for a reviewed graph load')
    from backend.Services.import_task_persistence import retained_rows
    try:rows=retained_rows(task,service()._task_snapshot_path(task_id))
    except ValueError as exc:raise HTTPException(409,str(exc)) from exc
    if not isinstance(rows,list) or not rows:raise HTTPException(409,'Complete retained import rows are required')
    plan={'schema':SCHEMA,'task_id':task_id,'filename':task.get('filename'),
          'rows_sha256':digest(rows),'row_count':len(rows),'schema_sha256':digest(task.get('auto_schema') or {}),
          'source_metadata_sha256':digest({key:task.get(key) for key in ('stats','file_type','parse_options')}),'workflow_id':task.get('workflow_id')}
    if source:
        if task.get('source_sha256') != source['sha256']:
            raise HTTPException(409, 'The retained source does not match the Change Request')
        plan['source'] = source
    return plan,digest(plan)


def valid(record):
    change=record.get('change_request') or {};plan=change.get('plan') or {};order=change.get('order') or {}
    return (change.get('state') in {'authorized','executing','executed','needs_recovery'} and plan.get('schema')==SCHEMA and plan.get('task_id')==record.get('task_id')
        and change.get('request_id')==record.get('task_id') and digest(plan)==change.get('plan_digest')
        and order.get('order_id')==record.get('task_id') and order.get('plan_digest')==change.get('plan_digest')
        and order.get('operation')==operation(plan)
        and bool(order.get('authorized_by')) and order_valid(change))


def load(task_id):
    record=store.get(task_id)
    if not record:raise HTTPException(404,'Import change request was not found')
    return record


def save(task_id,record):
    record['updated_at']=datetime.now(timezone.utc).isoformat()
    if not isinstance(store,PostgresRegistry):return store.put(task_id,deepcopy(record))
    return retain_native_change(store,task_id,record,'import_changes',task_id)


def view(task_id):
    record=load(task_id);change=record['change_request'];state=change['state']
    changed=False
    if state not in {'draft','executing','executed','needs_recovery'}:
        try:_,current=snapshot(task_id);changed=current!=change['plan_digest']
        except HTTPException:changed=True
    governed = bool(change['plan'].get('source', {}).get('governed_scope'))
    schema = schema_scope(change['plan'])
    documents = document_scope(change['plan'])
    task = {'status': 'staged'} if governed or schema or documents else (service().get_status(task_id) or {})
    if state=='executed' and documents:
        receipt = record.get('receipt') or {}
        changed = receipt.get('plan_digest') != change['plan_digest'] or receipt.get('status') != 'completed'
    elif state=='executed' and schema:
        receipt = record.get('receipt') or {}
        changed = receipt.get('plan_digest') != change['plan_digest'] or not receipt.get('ontology_id')
    elif state=='executed' and governed:
        receipt = record.get('receipt') or {}
        changed = receipt.get('plan_digest') != change['plan_digest'] or not receipt.get('run_id')
    elif state=='executed':
        receipt=record.get('receipt') or {}
        changed=(task.get('status')!='completed' or (service()._read_status_task(task_id) or {}).get('load_change_digest')!=change['plan_digest']
            or receipt.get('plan_digest')!=change['plan_digest'] or digest(task.get('result'))!=digest(receipt.get('result')))
    return {'preview_id':task_id,'task_id':task_id,'filename':record['name'],
        'current_plan_digest':change['plan_digest'],'scope_changed':changed,'already_applied':state=='executed',
        'authorization_valid':valid(record) and not changed,'change_request':deepcopy(change),
        'scope': ('Process the retained documents and keep their evidence.' if documents
                 else 'Create an ontology from this retained schema set.' if schema
                 else 'Review the retained source, workflow version and configuration.' if governed
                 else 'Load this exact retained import. Ontology mapping publication remains separately governed.'),
        'receipt':record.get('receipt'),'task_status':task.get('status')}


def draft(filename, actor):
    task_id = str(uuid4())
    plan = {'schema': SCHEMA, 'task_id': task_id, 'filename': filename}
    change = {'request_id': task_id, 'revision': 0, 'state': 'draft', 'plan': plan,
              'plan_digest': digest(plan), 'requested_by': actor,
              'reason': 'Load retained engineering records', 'order': None, 'history': []}
    record = {'task_id': task_id, 'name': filename or 'Import engineering records', 'change_request': change}
    save(task_id, record)
    return {'task_id': task_id, 'request_number': change.get('request_number')}


def bind_source(task_id, actor, filename, source_sha256, ontology_id, mapping, options, *, governed_scope=None, schema_set=None, document_scope=None, retain_source=None):
    record = load(task_id)
    change = record['change_request']
    if change['requested_by'] != actor:
        raise HTTPException(403, 'This import request belongs to another requester')
    if change['state'] != 'draft' or change['plan']['filename'] not in ('', filename):
        raise HTTPException(409, 'Select a draft request for this exact file')
    source = {'sha256': source_sha256, 'ontology_id': ontology_id,
              'ontology_mapping': mapping, 'parse_options': options}
    if governed_scope is not None:
        source['governed_scope'] = governed_scope
    if schema_set is not None:
        source['schema_set'] = schema_set
    if document_scope is not None:
        source['document_scope'] = document_scope
    if change['plan'].get('source') not in (None, source):
        raise HTTPException(409, 'The retained file or ontology selection differs from this request')
    if change['plan'].get('source') is None:
        if retain_source is not None:
            retain_source()
        record['name'] = filename
        change['plan']['filename'] = filename
        change['plan']['source'] = source
        change['plan_digest'] = digest(change['plan'])
        event(change, 'attach_source', actor)
        save(task_id, record)


def submit(task_id,actor,reason):
    if not isinstance(actor,str) or not actor.strip():raise HTTPException(403,'Authenticated approver required')
    with store.advisory_lock(task_id) as acquired:
        if acquired is False:raise HTTPException(409,'Import change is busy')
        old=store.get(task_id)
        if old and old['change_request']['state'] != 'draft':
            return view(task_id)
        if old and old['change_request']['requested_by'] != actor:
            raise HTTPException(403, 'This import request belongs to another requester')
        plan,checksum=snapshot(task_id)
        if old:
            change = old['change_request']
            if change['requested_by'] != actor:
                raise HTTPException(403, 'This import request belongs to another requester')
            source = change['plan'].get('source')
            if not source:
                raise HTTPException(409, 'Attach the source file before submitting')
            plan['source'] = source
            change.update(state='submitted', plan=plan, plan_digest=digest(plan),
                          reason=reason or change['reason'])
            event(change, 'submit', actor, change['reason'])
            save(task_id, old)
            return view(task_id)
        change={'request_id':task_id,'revision':0,'state':'submitted','plan':plan,'plan_digest':checksum,
                'requested_by':actor,'reason':reason or 'Load retained engineering records','order':None,'history':[]}
        event(change,'submit',actor,change['reason'])
        save(task_id,{'task_id':task_id,'name':plan['filename'],'change_request':change})
        return view(task_id)


def require_dispatch(task_id,task,config):
    """Revalidate the exact CO immediately before queuing and before graph work."""
    record=load(task_id);change=record['change_request'];plan=change['plan']
    if change['state']!='executing' or not valid(record) or operation(plan)!='load_retained_import':raise ValueError('An exact executing tracked import CO is required')
    if (task.get('load_change_digest')!=change['plan_digest'] or digest(task.get('parsed_rows'))!=plan['rows_sha256']
        or digest(config)!=plan['schema_sha256'] or digest({key:task.get(key) for key in ('stats','file_type','parse_options')})!=plan['source_metadata_sha256']
        or task.get('workflow_id')!=plan.get('workflow_id')):
        raise ValueError('Retained import or CO scope changed; no new graph dispatch is allowed')


def validate_governed_dispatch(change_id, definition, payload, *, existing_run=False):
    """Data Flow verifies the retained CO against the inputs it will persist."""
    if not change_id:
        raise HTTPException(409, 'A governed import change reference is required')
    record = load(change_id)
    change = record['change_request']
    plan = change['plan']
    scope = governed_scope(plan)
    allowed_states = {'executing', 'authorized', 'needs_recovery'} if existing_run else {'executing'}
    if not scope or change['state'] not in allowed_states or not valid(record):
        raise HTTPException(409, 'An exact executing governed import CO is required')
    configuration_id = scope.get('configuration_id')
    configuration = None
    if configuration_id:
        from backend.data_pipeline_service.semantic_configuration import get_configuration
        configuration = get_configuration(configuration_id)
    allowed = {'standard', 'representation', 'ceim_version', 'entities', 'relationships', 'artifact_ids',
               'source_system', 'source_file_id', 'execution_actor', 'idempotency_key', 'import_change_id',
               'import_plan_digest', 'configuration_id'}
    if (
        payload.keys() - allowed
        or payload.get('import_plan_digest') != change['plan_digest']
        or payload.get('idempotency_key') != change_id
        or payload.get('source_file_id') != str(uuid5(NAMESPACE_URL, "eif:governed-import:" + change_id))
        or payload.get('representation') != 'normalized-ceim-v1'
        or definition.get('job_id') != scope['job_id'] or definition.get('version') != scope['job_version']
        or digest(definition) != plan.get('workflow_sha256')
        or payload.get('artifact_ids') != [scope['artifact_id']]
        or payload.get('configuration_id') != configuration_id
        or (digest(configuration) if configuration is not None else None) != plan.get('configuration_sha256')
        or (payload.get('source_system') or '') != scope.get('source_system', '')
        or batch_digest(payload) != scope.get('batch_sha256')
    ):
        raise HTTPException(409, 'Governed import inputs do not match the retained CO')


async def governed_run(task_id, change, *, recover_only=False):
    from starlette.concurrency import run_in_threadpool
    from backend.artifact_store import ArtifactStore
    from .governed_import import governed_import

    plan = change['plan']
    scope = governed_scope(plan)
    known_run = (load(task_id).get('receipt') or {}).get('run_id') if recover_only else None
    if known_run:
        run = await governed_import.get_retained_run(known_run)
    else:
        _, path = await run_in_threadpool(ArtifactStore().resolve, scope['artifact_id'])
        content = await run_in_threadpool(path.read_bytes)
        references = {'import_change_id': task_id, 'import_plan_digest': change['plan_digest']}
        if scope.get('configuration_id'):
            references['configuration_id'] = scope['configuration_id']
        result = await governed_import.run_job(
            filename=plan['filename'], content=content, profile=scope['profile'], job_id=scope['job_id'],
            job_version=scope['job_version'], source_system=scope['source_system'],
            submission_id=task_id, change_scope=references, recover_only=recover_only,
        )
        run = result.get('run_manifest') or {}
    manifest = run.get('input_manifest') or {}
    if not run.get('run_id') or manifest.get('import_change_id') != task_id or manifest.get('import_plan_digest') != change['plan_digest']:
        raise HTTPException(503, 'Data Flow did not confirm the retained CO run')
    return run


async def register_schema_change(task_id, record, actor, reason):
    from starlette.concurrency import run_in_threadpool
    from .router import engineering_workflow

    change = record['change_request']
    scope = schema_scope(change['plan'])
    if not valid(record) or not scope:
        raise HTTPException(409, 'An authorized schema creation CO is required')

    def read_members():
        return [(name, path.read_bytes()) for name, path in schema_member_paths(scope)]

    members = await run_in_threadpool(read_members)
    root_name, root_content = members[0]
    mode = scope.get('generation_type', 'owl')
    preserved_output = mode in {'shacl', 'both'} or (mode == 'as_is' and scope.get('file_type') == 'xsd')
    if preserved_output:
        from backend.Services.ontology_upload_manager import OntologyUploadManager

        retained = await run_in_threadpool(
            OntologyUploadManager.save_ontology_file,
            filename=root_name, file_content=root_content, file_type=scope['file_type'],
            generation_type=mode, schema_files=dict(members[1:]), schema_type=scope.get('schema_type', 'schema'),
            ontology_name=scope['ontology_name'], prefix=scope['prefix'], description=scope['description'],
            change_id=task_id,
        )
        if retained.get('status') != 'success':
            raise HTTPException(retained.get('status_code', 503), 'Ontology output could not be retained')
        registration = {
            'ontology_id': retained.get('ontology_id'), 'version': retained.get('version'),
            'prefix': (retained.get('metadata') or {}).get('prefix'),
        }
    else:
        result = await engineering_workflow.run(
            filename=root_name, content=root_content, schema_files=dict(members[1:]), register=True, publish=False,
            ontology_name=scope['ontology_name'], prefix=scope['prefix'], description=scope['description'],
            request_id=task_id,
        )
        registration = result.get('ontology_registration') or {}
        if result.get('status') != 'registered':
            raise HTTPException(503, 'Ontology registration could not be verified')
    if not registration.get('ontology_id'):
        raise HTTPException(503, 'Ontology registration could not be verified')
    if scope['prefix'] and registration.get('prefix') != scope['prefix']:
        raise HTTPException(503, 'Ontology registration prefix does not match the approved change')
    artifact_id = registration.get('artifact_id')
    if not preserved_output and (not isinstance(artifact_id, str) or not re.fullmatch(r'sha256:[0-9a-f]{64}', artifact_id)):
        raise HTTPException(503, 'Ontology registration did not return a verifiable artifact identity')
    record['receipt'] = {'ontology_id': registration['ontology_id'], 'prefix': registration.get('prefix'),
                         'artifact_id': artifact_id, 'source_artifact_id': scope['members'][0]['artifact_id'],
                         'generation_type': mode, 'version': registration.get('version') or registration.get('source_version'),
                         'plan_digest': change['plan_digest'], 'status': 'registered'}
    change['state'] = 'executed'
    event(change, 'registration_verified', actor, reason)
    save(task_id, record)
    return view(task_id)


async def command(task_id,payload,actor):
    if not isinstance(actor,str) or not actor.strip():raise HTTPException(403,'Authenticated approver required')
    with store.advisory_lock(task_id) as acquired:
        if acquired is False:raise HTTPException(409,'Import change is busy')
        record=load(task_id);change=record['change_request'];action=payload.action
        if payload.expected_revision!=change['revision'] or payload.expected_plan_digest!=change['plan_digest']:
            raise HTTPException(409,'Import request changed; refresh its retained evidence')
        governed = bool(governed_scope(change['plan']))
        schema = schema_scope(change['plan'])
        documents = document_scope(change['plan'])
        if action=='reconcile':
            if change['state'] not in {'executing','needs_recovery'}:raise HTTPException(409,'No dispatched load to reconcile')
            if documents:
                from starlette.concurrency import run_in_threadpool
                from backend.Services.document_job_service import DocumentJobService

                job = await run_in_threadpool(DocumentJobService.get_status, task_id)
                if not job:
                    _, checksum = snapshot(task_id)
                    if not valid(record) or checksum != change['plan_digest']:
                        raise HTTPException(409, 'Document scope changed')
                    change['state'] = 'authorized'
                else:
                    if [item['artifact_id'] for item in documents['members']] != [
                        item.get('artifact_id') for item in job.get('source_artifacts', [])
                    ]:
                        raise HTTPException(409, 'The retained job does not match the approved document bundle')
                    status = job['status']
                    record['receipt'] = {'task_id': task_id, 'status': status, 'plan_digest': change['plan_digest']}
                    if status == 'completed':
                        from backend.artifact_store import ArtifactStore

                        result = job.get('result') or {}
                        evidence = result.get('evidence_artifact_id')
                        try:
                            if not evidence:
                                raise ValueError('Missing evidence artifact')
                            await run_in_threadpool(ArtifactStore().resolve, evidence)
                        except (ValueError, OSError) as exc:
                            raise HTTPException(409, 'The retained document evidence could not be verified') from exc
                        record['receipt']['evidence_artifact_id'] = evidence
                        change['state'] = 'executed'
                    elif status in {'partial', 'failed', 'cancelled'}:
                        change['state'] = 'needs_recovery'
                event(change, action, actor, payload.reason)
                save(task_id, record)
                return view(task_id)
            if schema:
                return await register_schema_change(task_id, record, actor, payload.reason)
            if governed:
                from .governed_import import GovernedRunNotFound

                try:
                    run = await governed_run(task_id, change, recover_only=True)
                except GovernedRunNotFound:
                    if (record.get('receipt') or {}).get('run_id') or not valid(record):
                        raise HTTPException(409, 'The prior run remains unresolved')
                    _, checksum = snapshot(task_id)
                    if checksum != change['plan_digest']:
                        raise HTTPException(409, 'Import baseline changed; review a new change')
                    change['state'] = 'authorized'
                    event(change, 'dispatch_not_retained', actor, 'No run was retained for the approved submission')
                    save(task_id, record)
                    return view(task_id)
                record['receipt'] = {'run_id': run['run_id'], 'plan_digest': change['plan_digest'], 'status': run['status']}
                if run['status'] in {'completed', 'quality_warning'}:
                    change['state'] = 'executed'
                elif run['status'] in {'failed', 'validation_failed', 'timed_out', 'cancelled'}:
                    change['state'] = 'needs_recovery'
                event(change, 'reconcile', actor, payload.reason)
                save(task_id, record)
                return view(task_id)
            task=service()._read_status_task(task_id) or {}
            if task.get('load_change_digest')!=change['plan_digest']:raise HTTPException(409,'Native load scope does not match the CO')
            if task.get('status')=='completed' and not task.get('committing') and task.get('result') and not task['result'].get('incomplete_relationships') and not task['result'].get('relationships_skipped'):
                change['state']='executed';record['receipt']={'task_id':task_id,'plan_digest':change['plan_digest'],'result':deepcopy(task['result'])}
            elif task.get('status')=='outcome_unknown':change['state']='needs_recovery'
            else:return view(task_id)
            event(change,'reconcile',actor,payload.reason);save(task_id,record);return view(task_id)
        if action in REVIEW_ACTIONS and change['state'] in REVIEW_ACTIONS[action]:
            if action not in {'cancel','reject'}:
                _,checksum=snapshot(task_id)
                if checksum!=change['plan_digest']:raise HTTPException(409,'Import scope changed; review a new source baseline')
            if action=='reject' and not payload.reason.strip():raise HTTPException(422,'Provide a return reason')
            change['state']={'accept':'accepted','authorize':'authorized','reject':'rejected','cancel':'cancelled'}[action]
            if action=='authorize':change['order']={'order_id':task_id,'plan_digest':change['plan_digest'],'operation':operation(change['plan']),'authorized_by':actor}
            event(change,action,actor,payload.reason);save(task_id,record);return view(task_id)
        if action!='execute' or change['state']!='authorized' or not valid(record):raise HTTPException(409,'An authorized import CO is required')
        _,checksum=snapshot(task_id)
        if checksum!=change['plan_digest']:raise HTTPException(409,'Import baseline changed')
        change['state']='executing';event(change,'execute',actor,payload.reason);save(task_id,record)
        try:
            if documents:
                from starlette.concurrency import run_in_threadpool
                from backend.Services.documents_api import queue_approved_documents

                job = await run_in_threadpool(queue_approved_documents, task_id, documents)
                record['receipt'] = {'task_id': task_id, 'status': job['status'], 'plan_digest': checksum}
                save(task_id, record)
                return view(task_id)
            if schema:
                return await register_schema_change(task_id, record, actor, payload.reason)
            if governed:
                run = await governed_run(task_id, change)
                record['receipt'] = {'run_id': run['run_id'], 'plan_digest': checksum, 'status': run['status']}
                save(task_id, record)
                return view(task_id)
            task=service()._restore_task(task_id)
            if not task:raise HTTPException(409,'Retained import could not be restored')
            task['load_change_digest']=checksum
            service()._persist_task(task_id)
            await service().commit_import(task_id)
        except Exception:
            change['state']='needs_recovery';event(change,'dispatch_unverified',actor);save(task_id,record);raise
        return view(task_id)
