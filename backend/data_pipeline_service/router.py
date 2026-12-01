"""OpenAPI contract for Spark-backed EIF data jobs."""
from __future__ import annotations

from backend.eif_platform.request_bodies import DocumentWorkflowBody, JobInputBody

from backend.eif_platform.request_bodies import ApprovalBody, JobDefinitionBody, JobPublicationBody, ScheduleBody
from backend.eif_platform.request_bodies import ReplayBody
from contextlib import nullcontext
import uuid

import json
import os
from backend.eif_platform.service_urls import service_url
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from backend.artifact_store import ArtifactStore
from backend.eif_platform.ontology_maintenance import ontology_writer
from backend.eif_platform.authorization import approval_identity, graph_read_identity, service_write_identity
from backend.eif_platform.network import bounded_timeout_seconds, service_bearer_headers, gateway_subscription_headers

from . import definition_changes
from . import job_definitions
from . import run_records
from .runner import SparkUnavailable, runner
from .handlers import registry as handler_registry
from . import worker_status


router = APIRouter(prefix="/pipeline", tags=["data-pipeline"])


@router.get('/jobs/execution-identity', summary='Resolve the connected data-job execution identity')
def execution_identity(request: Request, profile: str = 'DATA_JOB_EXECUTION_TOKEN'):
    if profile not in {'DATA_JOB_EXECUTION_TOKEN', 'DATA_JOB_APPROVAL_TOKEN', 'CEIM_PUBLISH_APPROVAL_TOKEN'}:
        raise HTTPException(422, 'Unsupported data-job identity profile')
    actor = approval_identity(request, {}, token_env=profile)
    return {'actor': actor, 'source': 'authenticated-connection'}


def _worker_execution_enabled() -> bool:
    return os.getenv("EIF_PIPELINE_EXECUTION_MODE", "worker").strip().lower() == "worker"


def _authorize_execution(request: Request, payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    actor = approval_identity(request, payload, token_env="DATA_JOB_EXECUTION_TOKEN")
    sanitized = {key: value for key, value in payload.items() if key not in {"approval_token", "approved_by"}}
    return actor, sanitized


def _supervisor_health() -> dict[str, Any]:
    from .app import supervisor
    return supervisor.health()


def _worker_summary() -> dict[str, Any]:
    try:
        return worker_status.summary()
    except RuntimeError:
        return {"workers": [], "worker_count": 0, "busy_workers": 0, "worker_registry_status": "unavailable"}


@router.get("/health", summary="Read Spark data-job execution readiness")
def health() -> dict[str, Any]:
    return {"service": "data-pipeline", **runner.health(), "scheduler": _supervisor_health(), **_worker_summary()}


@router.get("/execution-ready", summary="Check durable execution availability separately from API readiness")
def execution_ready() -> JSONResponse:
    try:
        evidence = worker_status.execution_readiness()
        return JSONResponse(status_code=200 if evidence['status'] == 'ready' else 503, content=evidence)
    except Exception:
        return JSONResponse(status_code=503, content={'status': 'not_ready', 'reason': 'WorkerRegistryUnavailable'})


@router.get("/telemetry", summary="Read UI-ready job telemetry for Siemens IX/ECharts monitoring")
def telemetry() -> dict[str, Any]:
    # Process telemetry is deliberately composed from the in-process Spark
    # view and durable run manifests. This gives the Data Flow UI quality,
    # lineage, checkpoint, and replay evidence after a worker restart.
    try:
        return {**runner.telemetry(), "scheduler": _supervisor_health(), "durable_job_telemetry": run_records.telemetry_summary(), **_worker_summary()}
    except RuntimeError as exc:
        raise _registry_error(exc) from exc


@router.post("/jobs/transform", summary="Run a bounded Spark quality transformation and return JSON")
def transform(payload: JobInputBody, request: Request) -> dict[str, Any]:
    _, payload = _authorize_execution(request, payload)
    if _worker_execution_enabled():
        raise HTTPException(status_code=409, detail="Direct Spark transforms are disabled in worker mode; run an approved data-job definition")
    try:
        return runner.transform_quality_summary(payload, correlation_id=getattr(request.state, "request_id", ""))
    except SparkUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/workflows/document-evidence/run", summary="Run the governed document evidence to CEIM workflow")
def run_document_evidence_workflow(payload: DocumentWorkflowBody, request: Request) -> dict[str, Any]:
    """Execute the fixed unstructured workflow with approved job versions."""
    actor, payload = _authorize_execution(request, payload)
    if _worker_execution_enabled():
        raise HTTPException(status_code=409, detail="Synchronous document workflows are disabled in worker mode; submit the approved stages as data jobs")
    try:
        return execute_document_evidence_workflow(
            payload, correlation_id=getattr(request.state, "request_id", ""), actor=actor,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SparkUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise _registry_error(exc) from exc


def _registry_error(exc: RuntimeError) -> HTTPException:
    return HTTPException(status_code=503, detail=f"Data-job control plane is unavailable: {exc}")


async def _reconcile_graph_publication(
    *, ontology_id: str, publication_id: str, headers: dict[str, str], timeout_seconds: float,
) -> dict[str, Any] | None:
    """Read the graph's durable receipt after an uncertain upstream response.

    This is intentionally a read, not a retry.  A matching receipt proves the
    canonical mutation completed; an absent receipt leaves the run safely
    awaiting publication for an operator to retry with the same run identity.
    """
    graph_url = service_url("GRAPH_SERVICE_URL", "http://127.0.0.1:8013")
    graph_root = graph_url if graph_url.endswith("/api/v1") else f"{graph_url}/api/v1"
    try:
        async with httpx.AsyncClient(timeout=min(timeout_seconds, 15), trust_env=False) as client:
            response = await client.get(
                f"{graph_root}/graph/ontologies/{ontology_id}/publications/{publication_id}", headers=service_bearer_headers("GRAPH_READ_TOKEN", service_name="graph publication receipts", endpoint=graph_root),
            )
        return dict(response.json()) if response.status_code == 200 else None
    except httpx.HTTPError:
        return None


def execute_configured_job(definition: dict[str, Any], payload: dict[str, Any], correlation_id: str, *, run_id: str | None = None) -> dict[str, Any]:
    """Shared bounded dispatcher for OpenAPI requests and scheduled retries."""
    run = run_records.start(definition, payload, correlation_id=correlation_id, **({'run_id':run_id} if run_id else {}))
    if definition["job_type"] in {"normalize-ceim", "validate-semantic-batch", "normalize-unstructured-ceim", "connector-ceim-normalize"}:
        standard = str(payload.get("standard") or "").strip().lower()
        if standard not in definition.get("allowed_standards", []):
            run_records.failed(run, "The request standard is not allowed by this data-job definition")
            error = ValueError("The request standard is not allowed by this data-job definition")
            error.eif_run_id = run["run_id"]
            raise error
    try:
        from .execution import execute_immediate_job
        result, persisted = execute_immediate_job(definition, payload, run)
    except Exception as exc:
        exc.eif_run_id = run['run_id']
        try:
            # Record the failure after leaving the expired execution context.
            run_records.failed(run, str(exc))
        except Exception as persistence_error:
            persistence_error.eif_run_id = run['run_id']
            raise
        raise
    from .analytics_evidence import run_result
    return {**run_result(result, persisted), "configured_job": {field: definition[field] for field in ("job_id", "name", "version", "job_type", "quality_profile", "owner")}}


from .execution import execute_claimed_job


def _approved_definition(reference: Any) -> dict[str, Any]:
    """Resolve one workflow stage to an approved, enabled job definition."""
    if not isinstance(reference, dict):
        raise ValueError("Each workflow stage must contain a job_id and version")
    job_id, version = str(reference.get("job_id") or ""), str(reference.get("version") or "")
    definition = job_definitions.get(job_id, version)
    if not definition:
        raise LookupError(f"Workflow job definition was not found: {job_id}:{version}")
    if definition.get("lifecycle_state") != "approved" or not definition.get("enabled"):
        raise ValueError(f"Workflow stage is not approved and enabled: {job_id}:{version}")
    return definition


def execute_document_evidence_workflow(payload: dict[str, Any], *, correlation_id: str, actor: str) -> dict[str, Any]:
    """Run the governed unstructured path with explicit artifact hand-offs.

    This small, fixed topology is intentional: documents are quality checked,
    structurally enriched, then mapped and semantically validated.  It does
    not accept arbitrary executable code or client-provided topology.  Every
    stage is an approved versioned job and raw document text remains in the
    immutable evidence artifact rather than the graph projection.
    """
    stages = payload.get("stages")
    if not isinstance(stages, dict):
        raise ValueError("stages must provide validation, enrichment, and normalization job references")
    expected = {
        "validation": "validate-unstructured-evidence",
        "enrichment": "enrich-document-evidence",
        "normalization": "normalize-unstructured-ceim",
    }
    definitions = {name: _approved_definition(stages.get(name)) for name in expected}
    for name, job_type in expected.items():
        if definitions[name]["job_type"] != job_type:
            raise ValueError(f"Workflow stage {name} must use job type {job_type}")

    source = {
        key: value for key, value in payload.items()
        if key in {"documents", "evidence_artifact_id", "artifact_ids", "source_system", "checkpoint", "next_checkpoint"}
    }
    source["execution_actor"] = actor
    validation = execute_configured_job(definitions["validation"], source, correlation_id)
    if validation.get("status") != "completed":
        return {"workflow": "document-evidence-to-ceim-v1", "status": "quality_warning", "stages": {"validation": validation}, "publication": "blocked; review unstructured evidence quality"}

    enrichment = execute_configured_job(definitions["enrichment"], source, correlation_id)
    if enrichment.get("status") != "completed":
        return {"workflow": "document-evidence-to-ceim-v1", "status": "quality_warning", "stages": {"validation": validation, "enrichment": enrichment}, "publication": "blocked; review document enrichment quality"}
    proposal_artifact_id = str(((enrichment.get("run_manifest") or {}).get("output_manifest") or {}).get("partition_artifacts", {}).get("accepted") or "")
    if not proposal_artifact_id:
        raise RuntimeError("Document enrichment did not retain an accepted proposal artifact")

    normalization = execute_configured_job(
        definitions["normalization"],
        {"proposal_artifact_id": proposal_artifact_id, "standard": "unstructured-evidence", "execution_actor": actor},
        correlation_id,
    )
    state = "completed" if normalization.get("status") == "completed" else "quality_warning"
    return {
        "workflow": "document-evidence-to-ceim-v1", "status": state,
        "stages": {"validation": validation, "enrichment": enrichment, "normalization": normalization},
        "accepted_semantic_run_id": (normalization.get("run_manifest") or {}).get("run_id"),
        "publication": "not_attempted; publish the accepted semantic run through the canonical approval endpoint",
    }


@router.get("/jobs/definitions", dependencies=[Depends(graph_read_identity)], summary="List durable, versioned data-job definitions")
def list_job_definitions(limit: int = 200, offset: int = 0) -> dict[str, Any]:
    if not 1 <= limit <= 500 or offset < 0:
        raise HTTPException(status_code=422, detail="limit must be 1-500 and offset must be 0 or greater")
    try:
        everything = job_definitions.all_definitions()
    except RuntimeError as exc:
        raise _registry_error(exc) from exc
    page = everything[offset:offset + limit]
    return {"definitions": page, "total": len(everything), "limit": limit, "offset": offset}


@router.get("/jobs/definitions/{job_id}/{version}", dependencies=[Depends(graph_read_identity)], summary="Read a specific data-job definition")
def get_job_definition(job_id: str, version: str) -> dict[str, Any]:
    try:
        record = job_definitions.get(job_id, version)
    except RuntimeError as exc:
        raise _registry_error(exc) from exc
    if not record:
        raise HTTPException(status_code=404, detail="Data job definition was not found")
    return record


@router.post("/jobs/definitions", status_code=201, summary="Create an immutable draft data-job definition")
def create_job_definition(payload: JobDefinitionBody, request: Request) -> dict[str, Any]:
    actor = service_write_identity(request, token_env="DATA_JOB_APPROVAL_TOKEN", default_actor="data-job-author")
    try:
        return job_definitions.create({**payload, "owner": actor})
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise _registry_error(exc) from exc


@router.post("/jobs/definitions/{job_id}/{version}/approve", summary="Approve a data-job definition for execution")
def approve_job_definition(job_id: str, version: str, payload: ApprovalBody, request: Request) -> dict[str, Any]:
    approver = approval_identity(request, payload, token_env="DATA_JOB_APPROVAL_TOKEN")
    try:
        return definition_changes.execute_legacy(job_id,version,'approve',{},payload,approver)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise _registry_error(exc) from exc


@router.post("/jobs/definitions/{job_id}/{version}/disable", summary="Disable a data-job definition immediately")
def disable_job_definition(job_id: str, version: str, payload: ApprovalBody, request: Request) -> dict[str, Any]:
    approver = approval_identity(request, payload, token_env="DATA_JOB_APPROVAL_TOKEN")
    try:
        return definition_changes.execute_legacy(job_id,version,'disable',{},payload,approver)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise _registry_error(exc) from exc


@router.post("/jobs/definitions/{job_id}/{version}/schedule", summary="Configure supervised execution from a retained immutable input")
def configure_job_schedule(job_id: str, version: str, payload: ScheduleBody, request: Request) -> dict[str, Any]:
    actor = approval_identity(request, payload, token_env="DATA_JOB_APPROVAL_TOKEN")
    replay_run_id = str(payload.get("replay_run_id") or "")
    try:
        prior = run_records.get(replay_run_id)
        if not prior or prior.get("job_id") != job_id or prior.get("job_version") != version:
            raise ValueError("replay_run_id must reference a retained run of the same job and version")
        return definition_changes.execute_legacy(job_id,version,'schedule',{key:payload[key] for key in ('replay_run_id','interval_seconds','retry_policy') if key in payload},payload,actor)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise _registry_error(exc) from exc


@router.post("/jobs/definitions/{job_id}/{version}/schedule/disable", summary="Disable supervised execution for a data-job definition")
def disable_job_schedule(job_id: str, version: str, payload: ApprovalBody, request: Request) -> dict[str, Any]:
    actor = approval_identity(request, payload, token_env="DATA_JOB_APPROVAL_TOKEN")
    try:
        return definition_changes.execute_legacy(job_id,version,'clear',{},payload,actor)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise _registry_error(exc) from exc


def _run_identity_headers(exc):
    run_id = getattr(exc, 'eif_run_id', None)
    return {'X-EIF-Run-ID': run_id, 'X-EIF-Run-Kind': 'pipeline'} if run_id else None


@router.post("/jobs/definitions/{job_id}/{version}/run", summary="Run an approved, enabled configured data job")
def run_configured_job(job_id: str, version: str, payload: JobInputBody, request: Request, receipt_only: bool = False) -> dict[str, Any]:
    actor, payload = _authorize_execution(request, payload)
    key = payload.get('idempotency_key') if payload.get('representation') == 'normalized-ceim-v1' else None
    run_id = str(uuid.uuid5(uuid.NAMESPACE_URL, json.dumps(['governed-input', actor, key]))) if key else None
    from .semantic_configuration import bind_context

    try:
        if receipt_only and run_id:
            with run_records.store.advisory_lock('submit:' + run_id) as acquired:
                if acquired is False:
                    raise HTTPException(409, 'Submission is active. Retry with the same reference.')
                existing = run_records.get(run_id)
        else:
            existing = run_records.get(run_id) if run_id else None
        if existing:
            payload = bind_context(payload, request.headers.get('configuration-context'), existing['job_type'])
            if not run_records.matches_submission(existing, {'job_id': job_id, 'version': version}, payload, actor):
                raise HTTPException(409, 'Submission reference is already bound to different inputs')
            return {'status': existing['status'], 'run': existing, 'run_manifest': existing, 'idempotent': True}
        if receipt_only:
            raise HTTPException(404, 'No retained run matches this submission')
        if (job_id == 'semantic-source-validation' or payload.get('source_file_id')) and not payload.get('import_change_id'):
            raise HTTPException(409, 'An authorized governed import CO is required')
        definition = job_definitions.get(job_id, version)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(503, 'Data-job execution unavailable; check its retained run.', headers=_run_identity_headers(exc)) from exc
    if not definition:
        raise HTTPException(status_code=404, detail="Data job definition was not found")
    if definition.get("lifecycle_state") != "approved" or not definition.get("enabled"):
        raise HTTPException(status_code=409, detail="Only an approved and enabled data-job definition can run")
    try:
        payload = bind_context(payload, request.headers.get('configuration-context'), definition['job_type'])
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    correlation_id = getattr(request.state, "request_id", "")
    payload = {**payload, "execution_actor": actor}
    try:
        if definition['job_type'] == 'oslc-snapshot-ingest':
            from backend.oslc_service.access import authorize
            authorize(actor, 'syncs', str(payload.get('snapshot_id','')))
            from backend.oslc_service.preparation import submit
            return submit(definition,payload,actor,correlation_id)
        if definition['job_type'] == 'rest-source-ingest':
            from .rest_submissions import submit
            return submit(definition, payload, actor, correlation_id)
        if definition['job_type'] == 'registered-source-ingest':
            from .rest_submissions import submit
            from . import connector_sources
            return submit(definition,payload,actor,correlation_id,source_store=connector_sources.store,
                          receipt_store=connector_sources.submissions,kind='connector')
        with (run_records.store.advisory_lock('submit:' + run_id) if run_id else nullcontext(True)) as acquired:
            if acquired is False:
                raise HTTPException(409, 'Submission is active. Retry with the same reference.')
            existing = run_records.get(run_id) if run_id else None
            if existing:
                if not run_records.matches_submission(existing, definition, payload, actor):
                    raise HTTPException(409, 'Submission reference is already bound to different inputs')
                return {'status': existing['status'], 'run': existing, 'run_manifest': existing, 'idempotent': True}
            if payload.get('import_change_id') or payload.get('import_plan_digest'):
                from backend.ingestion_service.import_change import validate_governed_dispatch

                validate_governed_dispatch(payload.get('import_change_id'), definition, payload)
            if _worker_execution_enabled():
                queued = run_records.enqueue(definition, payload, correlation_id=correlation_id, run_id=run_id)
                return {"status": "queued", "run": queued, "run_manifest": queued}
            return execute_configured_job(definition, payload, correlation_id, run_id=run_id)
    except HTTPException:
        raise
    except SparkUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc), headers=_run_identity_headers(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc), headers=_run_identity_headers(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, 'Data-job execution unavailable; check its retained run.', headers=_run_identity_headers(exc)) from exc
    except Exception as exc:
        raise HTTPException(503, 'Data-job execution failed; inspect the retained run before retrying', headers=_run_identity_headers(exc)) from exc


def _with_import_origin(record, origins):
    manifest = record.get('input_manifest') or {}
    change_id = manifest.get('import_change_id')
    if not change_id:
        return record
    if change_id not in origins:
        from backend.ingestion_service.import_change import load
        try:
            origins[change_id] = load(change_id)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            origins[change_id] = {}
    source = origins[change_id]
    change = source.get('change_request') or {}
    order = change.get('order') or {}
    if (
        not change.get('plan_digest')
        or change['plan_digest'] != manifest.get('import_plan_digest')
        or (source.get('receipt') or {}).get('run_id') != record.get('run_id')
    ):
        return record
    return {**record, 'import_origin': {
        'id': change_id, 'request_number': change.get('request_number'),
        'order_number': order.get('order_number'),
    }}


@router.get("/jobs/runs", dependencies=[Depends(graph_read_identity)], summary="List durable data-job run manifests")
def list_job_runs(limit: int = 100, offset: int = 0) -> dict[str, Any]:
    try:
        if offset < 0:
            raise HTTPException(422, 'offset must be nonnegative')
        if hasattr(run_records.store, 'page'):
            bounded = max(1, min(limit, 1000))
            total, runs = run_records.store.page(limit=bounded, offset=offset, order_field='started_at')
            origins = {}
            return {'runs': [_with_import_origin(run, origins) for run in runs], 'total': total, 'limit': bounded, 'offset': offset,
                    'next_offset': offset + bounded if offset + bounded < total else None}
        origins = {}
        return {"runs": [_with_import_origin(run, origins) for run in run_records.list_runs(limit=limit)]}
    except RuntimeError as exc:
        raise _registry_error(exc) from exc


@router.get("/jobs/runs/{run_id}", dependencies=[Depends(graph_read_identity)], summary="Read a durable data-job run manifest")
def get_job_run(run_id: str, request: Request = None) -> dict[str, Any]:
    try:
        record = run_records.get(run_id)
    except RuntimeError as exc:
        raise _registry_error(exc) from exc
    if not record:
        raise HTTPException(status_code=404, detail="Data job run was not found")
    analytics_inputs = None
    if record.get('job_type') == 'xml-analytics-materialize':
        try:
            retained = run_records.load_run_payload(record)
            analytics_inputs = {key: retained.get(key) for key in ('schema_artifact_id', 'xml_artifact_id', 'schema_dependencies')}
        except (RuntimeError, ValueError, OSError):
            pass  # Retained status remains readable if the original payload is unavailable.
    from backend.eif_platform.semantic_support import read_support
    intent = (record.get('output_manifest') or {}).get('publication_intent') or {}
    ontology_id = intent.get('ontology_id') or ((record.get('output_manifest') or {}).get('publication') or {}).get('ontology_id')
    return {**_with_import_origin(record, {}), 'analytics_inputs': analytics_inputs, 'semantic_support': read_support(ontology_id, dict(request.headers) if request else {}),
            'semantic_support_scope': 'Current publication model; pipeline validation and graph delivery receipts remain separate'}


@router.post("/jobs/runs/{run_id}/publish", summary="Publish an accepted semantic partition and advance its checkpoint")
async def publish_job_run(run_id: str, payload: JobPublicationBody, request: Request) -> dict[str, Any]:
    """Use the canonical CEIM API; advance the checkpoint only after success."""
    actor = approval_identity(request, payload, token_env="CEIM_PUBLISH_APPROVAL_TOKEN")
    from .publication_change import publication_lock
    async with publication_lock(run_id) as acquired:
        if not acquired:
            raise HTTPException(status_code=409, detail='Run publication is already in progress; refresh retained status')
        from .publication_change import execute_locked
        return await execute_locked(run_id,payload,request,actor)


async def _publish_job_run_locked(run_id, payload, request, actor):
    try:
        record = run_records.get(run_id)
        if not record:
            raise LookupError("Data job run was not found")
        output = dict(record.get("output_manifest") or {})
        from .publication_change import accepted_partition
        _,_,batch=await run_in_threadpool(accepted_partition,record)
        from .publication_scope import publication_scope
        ontology_id = publication_scope(payload, record, batch)
        publication_payload = {
            **batch,
            "ontology_id": ontology_id, "prefix": payload.get("prefix", "ceim"),
            "semantic_release": payload.get("semantic_release"),
            "source_system": payload.get("source_system") or batch.get("source_system") or record.get("source_system"),
            # A stable run id makes a successful graph commit recoverable if
            # the caller loses the CEIM response while the commit completes.
            "publication_id": run_id,
            "approved_by": actor,
        }
        # Authenticate the peer with its dedicated header, never a caller/body credential.
        publication_payload.pop("approval_token", None)
        intent = {key: publication_payload.get(key) for key in ("ontology_id", "prefix", "semantic_release", "source_system")}
        intent['batch_digest'] = run_records._digest(batch)
        previous_intent = output.get('publication_intent')
        previous_receipt = output.get('publication')
        if previous_intent and previous_intent != intent:
            raise ValueError('Run publication destination or content differs from the first attempt')
        if previous_receipt:
            if previous_receipt.get('ontology_id') != ontology_id:
                raise ValueError('Run already published to a different ontology')
            return record
        output['publication_intent'] = intent
        record = {**record, 'output_manifest': output}
        run_records.store.put(run_id, record)
        ceim_url = service_url("CEIM_SERVICE_URL", "http://127.0.0.1:8018/api/v1")
        ceim_root = ceim_url if ceim_url.endswith("/api/v1") else f"{ceim_url}/api/v1"
        forwarded_headers = {
            key: value for key, value in request.headers.items()
            if key.lower() in {"x-ms-client-principal", "x-eif-principal-id", "x-eif-roles", "x-depo-principal-id", "x-depo-roles"}
        }
        forwarded_headers.update(service_bearer_headers(
            "CEIM_PUBLISH_APPROVAL_TOKEN", service_name="CEIM", endpoint=ceim_root,
        ))
        def retain_publication(publication):
            # Managed releases advance their checkpoint only in receipt-only
            # reconciliation after a current graph receipt has been verified.
            if record.get('change_request'):return record
            return run_records.publication_succeeded(record,publication)

        publication_timeout = bounded_timeout_seconds("GRAPH_PUBLICATION_TIMEOUT_SECONDS", default=180)
        try:
            async with httpx.AsyncClient(timeout=publication_timeout, trust_env=False) as client:
                response = await client.post(f"{ceim_root}/ceim/publications/graph", json=publication_payload, headers=forwarded_headers)
        except httpx.TimeoutException as exc:
            # Never retry a mutation blindly. Query the graph's durable
            # receipt keyed by this run before reporting an uncertain result.
            receipt = await _reconcile_graph_publication(
                ontology_id=ontology_id, publication_id=run_id, headers=forwarded_headers, timeout_seconds=publication_timeout,
            )
            if receipt:
                return retain_publication({
                    "status": "published", "ontology_id": ontology_id,
                    "publication_id": run_id, "reconciled_after_timeout": True, "publication": receipt,
                })
            raise RuntimeError("Canonical publication timed out and no durable graph receipt was found; retry the same run to reconcile safely") from exc
        if response.is_error:
            if response.status_code in {502, 503, 504}:
                receipt = await _reconcile_graph_publication(
                    ontology_id=ontology_id, publication_id=run_id, headers=forwarded_headers, timeout_seconds=publication_timeout,
                )
                if receipt:
                    return retain_publication({
                        "status": "published", "ontology_id": ontology_id,
                        "publication_id": run_id, "reconciled_after_gateway_error": True, "publication": receipt,
                    })
            raise RuntimeError(f"Canonical publication returned HTTP {response.status_code}: {response.text[:500]}")
        return retain_publication(dict(response.json()))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (RuntimeError, httpx.HTTPError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/jobs/runs/{run_id}/replay", summary="Replay a retained immutable data-job input")
def replay_job_run(run_id: str, request: Request, authorization: ReplayBody | None = None) -> dict[str, Any]:
    actor = approval_identity(request, authorization or {}, token_env="DATA_JOB_EXECUTION_TOKEN")
    key = (authorization or {}).get('idempotency_key')
    replay_id = str(uuid.uuid5(uuid.NAMESPACE_URL, json.dumps([actor,run_id,key]))) if key else None
    try:
        # Receipt recovery does not need the original input or a still-enabled
        # definition. Current authorization and the exact actor/source binding
        # remain required; this branch never executes or enqueues work.
        existing = run_records.get(replay_id) if replay_id else None
        if existing:
            if existing.get('run_id') != replay_id or existing.get('replay_of') != run_id or existing.get('executed_by') != actor:
                raise HTTPException(409, 'Replay receipt does not match this submission')
            return {'status':existing['status'], 'run':existing, 'run_manifest':existing, 'idempotent':True}
        previous = run_records.get(run_id)
    except RuntimeError as exc:
        raise _registry_error(exc) from exc
    if not previous:
        raise HTTPException(status_code=404, detail="Data job run was not found")
    try:
        payload = {**run_records.replay_payload(previous), "execution_actor": actor}
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    try:
        definition = job_definitions.get(previous["job_id"], previous["job_version"])
        if not definition:
            raise LookupError("Data job definition was not found")
        if definition.get("lifecycle_state") != "approved" or not definition.get("enabled"):
            raise ValueError("Only an approved and enabled data-job definition can be replayed")
        with (run_records.store.advisory_lock('replay:' + replay_id) if replay_id else nullcontext(True)) as acquired:
            if acquired is False:
                raise HTTPException(409, 'Replay submission is already being reconciled; retry the same idempotency key')
            existing = run_records.get(replay_id) if replay_id else None
            if existing:
                if existing.get('run_id') != replay_id or existing.get('replay_of') != run_id or existing.get('executed_by') != actor:
                    raise HTTPException(409, 'Replay receipt does not match this submission')
                return {'status':existing['status'], 'run':existing, 'run_manifest':existing, 'idempotent':True}
            options = {'run_id':replay_id} if replay_id else {}
            if _worker_execution_enabled():
                queued = run_records.enqueue(definition, payload, correlation_id=getattr(request.state, "request_id", ""), **options)
                return {"status": "queued", "run": queued, "run_manifest": queued}
            return execute_configured_job(definition, payload, getattr(request.state, "request_id", ""), **options)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except SparkUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise _registry_error(exc) from exc


@router.post('/jobs/runs/{run_id}/reconcile-analytics', summary='Rebuild evidence for a committed XML analytics load without reloading data')
def reconcile_analytics_evidence(run_id: str, request: Request, payload: ApprovalBody) -> dict[str, Any]:
    actor = approval_identity(request, payload, token_env='DATA_JOB_EXECUTION_TOKEN')
    from .analytics_evidence import build_analytics_evidence
    try:
        with run_records.store.advisory_lock('analytics-evidence:' + run_id) as acquired:
            if not acquired:
                raise HTTPException(409, 'Analytics evidence reconciliation is already active')
            record = run_records.get(run_id)
            if not record:
                raise HTTPException(404, 'Data job run was not found')
            output = record.get('output_manifest') or {}
            if record.get('job_type') != 'xml-analytics-materialize' or record.get('status') != 'completed':
                raise HTTPException(409, 'Only a committed analytics run can rebuild evidence')
            if output.get('evidence_status') == 'available':
                return {'status': 'completed', 'evidence_status': 'available', 'run_manifest': record}
            receipt = output.get('ods_receipt')
            if output.get('evidence_status') != 'pending' or not receipt:
                raise HTTPException(409, 'No retained analytics receipt is available for reconciliation')
            inputs = run_records.load_run_payload(record)
            result = build_analytics_evidence(inputs, receipt)
            # This run is terminal: no worker can own it during evidence recovery.
            updated = {**record, 'worker_id': None, 'lease': None, 'evidence_reconciled_by': actor}
            persisted = run_records.complete(updated, result, expected_record=record)
            from .analytics_evidence import run_result
            return run_result(result, persisted)
    except (ValueError, OSError, RuntimeError) as exc:
        raise HTTPException(503, 'Analytics evidence recovery unavailable; inspect the retained run before retrying', headers={'X-EIF-Run-ID': run_id, 'X-EIF-Run-Kind': 'pipeline'}) from exc


from backend.eif_platform.request_bodies import PipelineChangeSubmission,PipelineChangeCommand


def _pipeline_release_actor(request: Request):
    return approval_identity(request,{},token_env='CEIM_PUBLISH_APPROVAL_TOKEN')


@router.get('/jobs/runs/{run_id}/change',dependencies=[Depends(graph_read_identity)])
async def pipeline_change_status(run_id: str):
    from .publication_change import view
    return await view(run_id)


@router.post('/jobs/runs/{run_id}/change/submit')
@ontology_writer
async def pipeline_change_submit(run_id: str,payload: PipelineChangeSubmission,actor: str=Depends(_pipeline_release_actor)):
    from .publication_change import submit
    return await submit(run_id,payload.publication,payload.reason,actor)


@router.post('/jobs/runs/{run_id}/change')
@ontology_writer
async def pipeline_change_command(run_id: str,payload: PipelineChangeCommand,request: Request,actor: str=Depends(_pipeline_release_actor)):
    from .publication_change import command
    return await command(run_id,payload,request,actor)


from backend.eif_platform.request_bodies import DefinitionChangeSubmission, MergeChangeCommand

@router.post('/jobs/definition-changes',status_code=201,summary='Submit a retained workflow maintenance CR')
def submit_definition_change(payload: DefinitionChangeSubmission,request: Request):
    actor=approval_identity(request,{},token_env='DATA_JOB_APPROVAL_TOKEN')
    return definition_changes.submit(payload,actor)

@router.get('/jobs/definition-changes/{identifier}/change',dependencies=[Depends(graph_read_identity)],summary='Read exact workflow maintenance CR/CO scope')
def read_definition_change(identifier: str):
    return definition_changes.view(identifier)

@router.post('/jobs/definition-changes/{identifier}/change',summary='Review, authorize and apply a workflow maintenance CO')
def command_definition_change(identifier: str,payload: MergeChangeCommand,request: Request):
    actor=approval_identity(request,{},token_env='DATA_JOB_APPROVAL_TOKEN')
    return definition_changes.command(identifier,payload,actor)
