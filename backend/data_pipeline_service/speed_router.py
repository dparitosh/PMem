from __future__ import annotations

from backend.eif_platform.request_bodies import ApprovalBody, JobPublicationBody, SpeedEventBody, SpeedReconciliationBody, SpeedSourceBody, EventJobBody, MergeChangeCommand

import json
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from fastapi import APIRouter, HTTPException, Request, Query, Depends, File, Form, UploadFile
from starlette.concurrency import run_in_threadpool
from backend.eif_platform.authorization import approval_identity, graph_read_identity, recorded_approver
from . import speed_path

router = APIRouter(prefix="/pipeline/speed", tags=["speed-path"])

@router.get("/sources", dependencies=[Depends(graph_read_identity)])
def list_sources() -> dict[str, Any]: return {"sources": speed_path.list_sources()}

@router.post("/sources", status_code=201)
def create_source(payload: SpeedSourceBody, request: Request) -> dict[str, Any]:
    actor = approval_identity(request, payload, token_env="SPEED_PATH_APPROVAL_TOKEN")
    try: return speed_path.register_source(payload, actor)
    except FileExistsError as exc: raise HTTPException(409, str(exc)) from exc
    except speed_path.SpeedConflict as exc: raise HTTPException(409,str(exc)) from exc
    except ValueError as exc: raise HTTPException(422, str(exc)) from exc

@router.post("/sources/{source_id}/approve")
def approve_source(source_id: str, payload: ApprovalBody, request: Request) -> dict[str, Any]:
    # The credential authorizes the approval; the named approver is recorded as approved_by.
    # Ownership (the field event sync checks) is unchanged.
    actor = recorded_approver(approval_identity(request, payload, token_env="SPEED_PATH_APPROVAL_TOKEN"), payload)
    try: return speed_path.approve_source(source_id, actor)
    except LookupError as exc: raise HTTPException(404, str(exc)) from exc

@router.get("/events", dependencies=[Depends(graph_read_identity)])
def list_events(limit: int = Query(100,ge=1,le=1000), offset: int = Query(0,ge=0)) -> dict[str, Any]: return {"events": speed_path.list_events(limit,offset)}

@router.post("/events", status_code=202)
def capture_event(payload: SpeedEventBody, request: Request) -> dict[str, Any]:
    actor = approval_identity(request, payload, token_env="SPEED_EVENT_TOKEN")
    try: return speed_path.capture_event(payload, actor)
    except speed_path.SpeedConflict as exc: raise HTTPException(409,str(exc)) from exc
    except ValueError as exc: raise HTTPException(422, str(exc)) from exc

class PLMDecisionProjection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    case_iri: str = Field(max_length=1024, pattern=r"^(https?://|urn:)\S+$")
    option_iri: str = Field(max_length=1024, pattern=r"^(https?://|urn:)\S+$")
    turtle: str = Field(min_length=1, max_length=250_000)


class PLMEvent(BaseModel):
    model_config = ConfigDict(extra='forbid')

    event_id: str = Field(min_length=1, max_length=128, pattern=r'^\S(?:.*\S)?$')
    standard: str = Field(min_length=1, max_length=64)
    occurred_at: str = Field(min_length=1, max_length=64)
    change_id: str | None = Field(default=None, max_length=256, pattern=r"^\S(?:.*\S)?$")
    issue_id: str | None = Field(default=None, max_length=256, pattern=r"^\S(?:.*\S)?$")
    object_id: str = Field(min_length=1, max_length=512)
    revision: str = Field(min_length=1, max_length=128)
    revision_uri: str | None = Field(default=None, max_length=1024, pattern=r"^(https?://|urn:)\S+$")
    configuration_context: str | None = Field(default=None, max_length=1024)
    analytics_configuration_context: str | None = Field(default=None, max_length=1024)
    decision_question: str = Field(min_length=1, max_length=2000)
    records: dict[str, Any]
    decision_type: Literal["permanent_correction", "advisory"] | None = None
    decision_projection: PLMDecisionProjection | None = None

    @model_validator(mode="after")
    def validate_origin(self):
        if not (self.change_id or self.issue_id):
            raise ValueError("Supply a source change or quality issue identifier")
        if self.decision_projection and not self.change_id:
            raise ValueError("Link a Change Request before supplying a correction projection")
        return self



def _plm_source(source_id, request):
    actor = approval_identity(request, {}, token_env='SPEED_EVENT_TOKEN')
    source = speed_path.sources.get(source_id)
    if not source or source.get('lifecycle_state') != 'approved' or not source.get('enabled') or source.get('owner') != actor:
        raise HTTPException(404, 'No approved PLM source is assigned to this identity')
    return actor


def _plm_status(record):
    return {
        'tracking_id': record['event_id'],
        'source_id': record['source_id'],
        'status': record['status'],
        'reconciliation_id': record.get('reconciliation_id'),
        'decision_path': '/api/v1/plm-events/' + record['event_id'] + '/decision',
    }


# The bearer check runs inside _plm_source, not as a dependency, so the generated
# OpenAPI document cannot infer it. Declare it here so Swagger sends the token.
@router.post('/plm/sources/{source_id}/events', status_code=202,
             openapi_extra={'security': [{'BearerKey': []}, {'ApiKey': []}]})
def capture_plm_event(source_id: str, payload: PLMEvent, request: Request):
    actor = _plm_source(source_id, request)
    return _capture_plm(source_id, payload, actor)


def _capture_plm(source_id, payload, actor, attachment=None):
    tracking_id = 'plm-' + speed_path._digest([source_id, payload.event_id]).split(':', 1)[1]
    event = {
        'event_id': tracking_id, 'source_id': source_id,
        'standard': payload.standard, 'occurred_at': payload.occurred_at,
        'resource_id': payload.object_id, 'records': payload.records,
        'plm_context': payload.model_dump(exclude={'records', 'standard', 'occurred_at'} | {
            field for field in ('decision_type', 'decision_projection', 'revision_uri', 'change_id', 'issue_id', 'analytics_configuration_context') if getattr(payload, field) is None
        }),
        **({'source_attachment': attachment} if attachment else {}),
    }
    try:
        return _plm_status(speed_path.capture_event(event, actor))
    except speed_path.SpeedConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


class PLMFileEvent(PLMEvent):
    records: dict[str, Any] = Field(default_factory=dict)


@router.post('/plm/sources/{source_id}/file-events', status_code=202)
async def capture_plm_file_event(
    source_id: str, request: Request, event: str = Form(..., max_length=1_048_576),
    file: UploadFile = File(...),
):
    from backend.artifact_store import ArtifactStore
    from backend.ingestion_service.router import _read_bounded_upload

    actor = await run_in_threadpool(_plm_source, source_id, request)
    try:
        payload = PLMFileEvent.model_validate_json(event)
    except ValidationError as exc:
        raise HTTPException(422, 'Provide a valid PLM event envelope') from exc
    name = (file.filename or '').replace('\\', '/').rsplit('/', 1)[-1]
    if not name or len(name) > 255 or any(ord(char) < 32 for char in name):
        raise HTTPException(422, 'Provide a valid source file name')
    try:
        content = await _read_bounded_upload(file)
    finally:
        await file.close()
    if not content:
        raise HTTPException(422, 'The source attachment is empty')
    artifact = await run_in_threadpool(
        ArtifactStore().ingest_bytes, content, filename=name, kind='plm-event-source',
        media_type='application/octet-stream', provenance={'source_id': source_id, 'event_id': payload.event_id},
    )
    return await run_in_threadpool(
        _capture_plm, source_id, payload, actor,
        {'artifact_id': artifact['artifact_id'], 'filename': name},
    )


@router.get('/plm/sources/{source_id}/events/{tracking_id}')
def plm_event_status(source_id: str, tracking_id: str, request: Request):
    actor, record = _owned_plm_event(source_id, tracking_id, request)
    status = _plm_status(record)
    if record.get('reconciliation_id'):
        review = speed_path.reconciliations.get(record['reconciliation_id']) or {}
        if review.get('event_ids') == [tracking_id] and review.get('created_by') == actor:
            status['processing'] = speed_path.review_context(record['reconciliation_id'])['lineage']
    return status

def _owned_plm_event(source_id, tracking_id, request):
    actor = _plm_source(source_id, request)
    record = speed_path.events.get(tracking_id)
    if (not tracking_id.startswith('plm-') or not record or record['source_id'] != source_id
            or record.get('captured_by') != actor):
        raise HTTPException(404, 'PLM event was not found')
    return actor, record


class PLMProcessingRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    job_id: str = Field(min_length=1, max_length=128)
    version: str = Field(pattern=r'^\d+\.\d+\.\d+$')


@router.post('/plm/sources/{source_id}/events/{tracking_id}/prepare', status_code=202)
def prepare_plm_processing(source_id: str, tracking_id: str, payload: PLMProcessingRequest, request: Request):
    """Prepare a CR for the exact retained event. Approval is handled by Change Control."""
    actor, record = _owned_plm_event(source_id, tracking_id, request)
    from backend.artifact_store import ArtifactStore
    from .event_change import propose

    try:
        _, path = ArtifactStore().resolve(record['artifact_id'])
        event = json.loads(path.read_bytes())
        if speed_path._digest(event) != record['payload_digest']:
            raise ValueError('Retained event digest mismatch')
        event_context = event['plm_context']
        context = event_context.get('analytics_configuration_context')
        if context is None:
            # Earlier clients supplied a local analytics baseline in configuration_context.
            from urllib.parse import urlsplit
            legacy = event_context.get('configuration_context') or ''
            if urlsplit(legacy).path.startswith('/oslc/lifecycle/analytics-baselines/'):
                context = legacy
        review = speed_path.reconcile([tracking_id], actor)
        if review['status'] != 'ready_for_approved_publication':
            raise HTTPException(409, 'Event validation requires correction before processing')
        change = propose(review['reconciliation_id'], payload.job_id, payload.version,
                         speed_path._digest(review), actor, context)
    except (ValueError, OSError, LookupError) as exc:
        raise HTTPException(409, 'Retained event could not be prepared') from exc

    return {
        'tracking_id': tracking_id,
        'reconciliation_id': review['reconciliation_id'],
        'processing_change_id': change['preview_id'],
        'change_request_number': change['change_request'].get('request_number'),
        'status': change['change_request']['state'],
    }


@router.post("/reconciliations", status_code=202)
def reconcile(payload: SpeedReconciliationBody, request: Request) -> dict[str, Any]:
    actor = approval_identity(request, payload, token_env="SPEED_EVENT_TOKEN")
    try: return speed_path.reconcile(list(payload.get("event_ids") or []), actor)
    except LookupError as exc: raise HTTPException(404, str(exc)) from exc
    except speed_path.SpeedConflict as exc: raise HTTPException(409,str(exc)) from exc
    except ValueError as exc: raise HTTPException(422, str(exc)) from exc


@router.post('/reconciliations/{reconciliation_id}/jobs/preview')
def preview_event_job(reconciliation_id: str, payload: EventJobBody, request: Request):
    actor = approval_identity(request, {}, token_env='DATA_JOB_EXECUTION_TOKEN')
    from .event_jobs import preview

    try:
        return preview(reconciliation_id, payload.job_id, payload.version, payload.expected_digest, actor,
                       request.headers.get('configuration-context'))
    except (ValueError, OSError) as exc:
        raise HTTPException(409, 'Retained event input could not be verified') from exc


@router.post('/reconciliations/{reconciliation_id}/jobs',status_code=202)
def prepare_event_job(reconciliation_id:str,payload:EventJobBody,request:Request):
    actor=approval_identity(request,{},token_env='DATA_JOB_EXECUTION_TOKEN')
    from .event_change import propose
    try:
        return propose(reconciliation_id,payload.job_id,payload.version,payload.expected_digest,actor,
                       request.headers.get('configuration-context'))
    except (ValueError,OSError) as exc:raise HTTPException(409,'Retained event input could not be verified; restore its evidence before retrying') from exc

@router.get('/event-changes/{identifier}/change', dependencies=[Depends(graph_read_identity)])
def event_change_status(identifier: str):
    from .event_change import view

    return view(identifier)


@router.post('/event-changes/{identifier}/change')
def event_change_command(identifier: str, payload: MergeChangeCommand, request: Request):
    from backend.eif_platform.project_approval import review_actor, EVENT_REVIEW_ROLES
    from .event_change import command

    if payload.action in EVENT_REVIEW_ROLES:
        actor = review_actor(request, 'DATA_JOB_EXECUTION_TOKEN', EVENT_REVIEW_ROLES[payload.action])
    else:
        actor = approval_identity(request, {}, token_env='DATA_JOB_EXECUTION_TOKEN')

    return command(identifier, payload, actor, getattr(request.state, 'request_id', ''))


@router.post('/reconciliations/{reconciliation_id}/publish')
async def publish(reconciliation_id:str,payload:JobPublicationBody,request:Request):
    approval_identity(request,payload,token_env='CEIM_PUBLISH_APPROVAL_TOKEN')
    from .event_jobs import linked_run
    review=speed_path.reconciliations.get(reconciliation_id)
    if not review:raise HTTPException(404,'Event review was not found')
    record=linked_run(review)
    if not record:raise HTTPException(409,'Process these events with an approved workflow, then submit and authorize its Change Control request')
    from .router import publish_job_run
    return await publish_job_run(record['run_id'],payload,request)


@router.get('/plm/quality-issues', dependencies=[Depends(graph_read_identity)])
def retained_quality_issues(limit: int = Query(25, ge=1, le=50), offset: int = Query(0, ge=0)):
    """List retained provider issue events and their verified decision handoff."""
    from backend.artifact_store import ArtifactStore

    rows = speed_path.list_events(limit + 1, offset)
    issues = []
    unreadable = 0
    for row in rows[:limit]:
        tracking_id = row.get('event_id', '')
        if not tracking_id.startswith('plm-'):
            continue
        try:
            _, path = ArtifactStore().resolve(row['artifact_id'])
            if path.stat().st_size > 1_048_576:
                raise ValueError('Retained event exceeds the intake limit')
            event = json.loads(path.read_bytes())
            if speed_path._digest(event) != row['payload_digest']:
                raise ValueError('Retained event digest changed')
            context = event['plm_context']
        except (OSError, ValueError, KeyError, TypeError):
            unreadable += 1
            continue
        if not isinstance(context, dict) or not context.get('issue_id'):
            continue
        issue = {
            'issue_id': context['issue_id'], 'tracking_id': tracking_id,
            'provider_id': row.get('source_id'), 'source_change_id': context.get('change_id'),
            'standard': row.get('standard'),
            'affected_item': context.get('object_id'), 'revision': context.get('revision'),
            'configuration': context.get('configuration_context'),
        }
        if row.get('reconciliation_id'):
            try:
                evidence = decision_evidence(row['reconciliation_id'])
                if evidence['tracking_id'] == tracking_id:
                    case = evidence['decision_case']
                    issue['change'] = {key: case.get(key) for key in
                        ('governed_request_id', 'change_request_number', 'change_order_number')}
            except HTTPException as exc:
                if exc.status_code not in {404, 409}:
                    raise
        issues.append(issue)
    return {'issues': issues, 'unreadable': unreadable, 'has_more': len(rows) > limit}


@router.get('/plm/events/{tracking_id}/decision-evidence', dependencies=[Depends(graph_read_identity)])
def tracking_decision_evidence(tracking_id: str):
    event = speed_path.events.get(tracking_id) if tracking_id.startswith('plm-') else None
    if not event or not event.get('reconciliation_id'):
        raise HTTPException(404, 'A reconciled PLM event is required')
    evidence = decision_evidence(event['reconciliation_id'])
    if evidence['tracking_id'] != tracking_id:
        raise HTTPException(409, 'PLM event lineage changed')
    return evidence


def _verify_decision_processing_scope(change, run, reconciliation_id, event_ids, artifact_id):
    from .event_change import valid

    if not valid(change):
        raise HTTPException(409, 'Verify the governed processing result first')
    request = change['change_request']
    plan = request['plan']
    manifest = run.get('input_manifest') or {}
    if (
        request['state'] != 'executed'
        or (change.get('receipt') or {}).get('run_id') != run['run_id']
        or plan.get('reconciliation_id') != reconciliation_id
        or plan.get('event_ids') != event_ids
        or manifest.get('event_change_id') != request.get('request_id')
        or manifest.get('event_review_id') != reconciliation_id
        or manifest.get('event_plan_digest') != request.get('plan_digest')
        or manifest.get('event_intent_digest') != plan.get('event_intent_digest')
        or manifest.get('configuration_id') != plan.get('configuration_id')
        or run.get('job_id') != plan.get('job_id')
        or run.get('job_version') != plan.get('job_version')
        or not artifact_id
        or artifact_id not in (plan.get('artifact_ids') or [])
        or artifact_id not in (manifest.get('artifact_ids') or [])
    ):
        raise HTTPException(409, 'Decision evidence does not match the authorized processing scope')

    if plan.get('configuration_id'):
        from .semantic_configuration import get_configuration

        current = get_configuration(plan['configuration_id'])
        if not current or speed_path._digest(current) != plan.get('configuration_digest'):
            raise HTTPException(409, 'The approved processing configuration changed')


@router.get('/reconciliations/{reconciliation_id}/decision-evidence', dependencies=[Depends(graph_read_identity)])
def decision_evidence(reconciliation_id: str):
    """Expose the reviewed PLM decision scope to Agent Control."""
    from backend.artifact_store import ArtifactStore
    from .event_jobs import linked_run
    from .event_change import load

    review = speed_path.reconciliations.get(reconciliation_id) or {}
    ids = review.get('event_ids', [])
    if len(ids) != 1 or not ids[0].startswith('plm-'):
        raise HTTPException(404, 'A retained PLM event review is required')
    run = linked_run(review)
    if not run or run.get('status') != 'completed' or not review.get('validation', {}).get('conforms'):
        raise HTTPException(409, 'The approved processing result is required')
    change_id = (run.get('input_manifest') or {}).get('event_change_id')
    change = load(change_id) if change_id else {}
    retained = speed_path.events.get(ids[0]) or {}
    if retained.get('reconciliation_id') != reconciliation_id:
        raise HTTPException(409, 'PLM event lineage changed')
    _verify_decision_processing_scope(change, run, reconciliation_id, ids, retained.get('artifact_id'))
    try:
        _, path = ArtifactStore().resolve(retained['artifact_id'])
        event = json.loads(path.read_bytes())
        if speed_path._digest(event) != retained['payload_digest']:
            raise ValueError('Event digest changed')
        context = event['plm_context']
    except (KeyError, ValueError, OSError) as exc:
        raise HTTPException(409, 'Retained PLM evidence could not be verified') from exc
    if not isinstance(context, dict) or not all(
        isinstance(context.get(key), str) and context[key].strip()
        for key in ('object_id', 'revision')
    ) or not any(isinstance(context.get(key), str) and context[key].strip()
                 for key in ('change_id', 'issue_id')):
        raise HTTPException(409, 'The retained source change or quality issue and affected item are required')
    decision_case = {
        'source_provider_id': retained.get('source_id'),
        'source_change_id': context.get('change_id'),
        **({'source_issue_id': context['issue_id']} if context.get('issue_id') else {}),
        'decision_type': context.get('decision_type'),
        'change_request_number': change['change_request'].get('request_number'),
        'governed_request_id': change_id,
        'governed_plan_digest': change['change_request']['plan_digest'],
        'change_order_number': (change['change_request'].get('order') or {}).get('order_number'),
        'change_order_scope': 'event_processing',
        'affected_item': {'id': context['object_id'], 'revision': context['revision'],
                          'configuration': context.get('configuration_context'),
                          'revision_uri': context.get('revision_uri')},
    }
    return {'reconciliation_id': reconciliation_id, 'run_id': run['run_id'],
            'context': {key: value for key, value in context.items() if key != 'decision_projection'},
            'decision_projection': context.get('decision_projection'),
            'measurement_comparison': (event.get('records') or {}).get('measurement_comparison'),
            'decision_case': decision_case, 'tracking_id': ids[0]}


@router.get('/reconciliations/{reconciliation_id}', dependencies=[Depends(graph_read_identity)])
def reconciliation_evidence(reconciliation_id: str):
    try:return speed_path.review_context(reconciliation_id)
    except LookupError as exc:raise HTTPException(404,str(exc)) from exc


@router.get('/reconciliations', dependencies=[Depends(graph_read_identity)])
def reconciliation_list(limit:int=Query(25,ge=1,le=100),offset:int=Query(0,ge=0)):
    total,rows=speed_path.reconciliations.page(limit=limit,offset=offset,order_field='created_at',
        projection={key:[key] for key in ('reconciliation_id','status','standard','created_at','counts','name','processing_job')})
    from .event_jobs import lineage
    for row in rows:row['lineage']=lineage(row)
    return {'reconciliations':rows,'total':total,'next_offset':offset+limit if offset+limit<total else None}
