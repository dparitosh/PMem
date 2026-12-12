"""Owned durable read goals, executed by the existing workflow worker."""
import asyncio
import copy
from hashlib import sha256
import os
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from backend.routes.admin_routes import require_admin_api_key
from backend.mesh_store import PostgresRegistry
from backend.eif_platform.authorization import change_control_identity, graph_read_identity
from backend.eif_platform.network import agent_run_timeout_seconds, bounded_timeout_seconds
from backend.eif_platform.request_bodies import ToolSuggestionBody
from . import goal_runner as engine
from .dt_bindings import PLM_RCA_TOOLS
from .correction_handoff import build_correction_handoff, retained_correction_handoff
from . import sessions
from .prompt_security import protect
from .durable_workflows import credential_snapshot, transport_snapshot
from .workflow_control import execution_heartbeat, last_activity

router = APIRouter(prefix='/api/v1', tags=['read-goals'])
PLM_EVIDENCE_TOOLS = {
    'pipeline.reconciliation.evidence': 'reconciliation_id',
    'pipeline.run.evidence': 'run_id',
}



def _submitting_principal():
    from backend.eif_platform.trace_context import submitting_principal
    return submitting_principal()

def next_plm_evidence_action(record):
    # Required API reads are deterministic; the agent interprets their results.
    if not record['context'].get('plm_decision'):
        return None
    if not record['plans']:
        return {'tool_id': 'goal.plan', 'inputs': {'subtasks': [
            'Read the retained provider event, originating CR or issue, and affected scope',
            'Read the verified processing run and distinguish its authorization from corrective work',
        ]}}
    attempted = {item.get('tool_id') for item in record['observations']}
    for tool, field in PLM_EVIDENCE_TOOLS.items():
        if tool not in attempted:
            return {'tool_id': tool, 'inputs': {field: record['scope'][field]}}
    return None


store = PostgresRegistry('agentic_goal_runs_v1')
heartbeats = PostgresRegistry('agentic_goal_heartbeats_v1')
plm_prompts = PostgresRegistry('agentic_task_prompts_v1')
PLM_TASK = 'plm-decision'
DEFAULT_PLM_PROMPT = {
    'revision': 0,
    'task_prompt': 'Assess the current 8D stage and report the evidence-backed advisory outcome and one next action.',
    'system_prompt': '',
}
PLM_8D_SCOPE = (
    'Treat the originating Change Request or issue and its affected revisions and configuration as the case scope. '
    'Separate D3 containment from permanent correction. In D4 distinguish occurrence cause and escape point and identify missing verified evidence. '
    'In D5 discuss recorded options only. For D6 actual work and effectiveness and D7 prevention deliverables, require both the governing CR and the exact authorizing CO for each task. '
    'An event-processing or graph-publication CO does not authorize corrective or preventive work. '
    'If D7 work is outside its CO, flag it for Change Control to authorize a follow-on CO or a linked CR and CO when scope expands. '
    'D8 closure requires effectiveness and prevention evidence. Give an advisory finding and one review action; do not approve, execute, release or claim writeback.'
)


class PLMPromptUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision: int = Field(ge=0)
    task_prompt: str = Field(min_length=1, max_length=1500)
    system_prompt: str = Field(max_length=1500)


@router.get('/task-prompts/plm-decision')
def plm_prompt_settings(actor=Depends(require_admin_api_key)):
    return plm_prompts.get(PLM_TASK) or DEFAULT_PLM_PROMPT


@router.put('/task-prompts/plm-decision')
def update_plm_prompt(payload: PLMPromptUpdate, actor=Depends(require_admin_api_key)):
    current = plm_prompts.get(PLM_TASK)
    if payload.revision != (current or DEFAULT_PLM_PROMPT)['revision'] or not payload.task_prompt.strip():
        raise HTTPException(409, 'Reload the prompt before saving, and supply a task prompt')
    updated = {**payload.model_dump(), 'revision': payload.revision + 1, 'updated_by': actor}
    if current is None:
        try:
            plm_prompts.create(PLM_TASK, updated)
        except FileExistsError as exc:
            raise HTTPException(409, 'The prompt changed; reload before saving') from exc
    elif not plm_prompts.compare_and_put(PLM_TASK, current, updated):
        raise HTTPException(409, 'The prompt changed; reload before saving')
    return updated



def selected(agent_id):
    from . import router as routes
    source = routes.catalog.read()
    agent = routes.catalog.item('agents', agent_id, source=source)
    tools = engine.read_tools(agent, source['tools'], lambda payload: routes._plan(payload, source))
    return agent, tools


def scoped_tools(tools, context):
    """A selected recommendation needs its own read, not every analyst tool."""
    from .recommendation_goals import selection
    context = context or {}
    if context.get('plm_decision') is True:
        return [tool for tool in tools if tool['id'] in PLM_EVIDENCE_TOOLS]
    chosen = selection(context)
    if chosen:
        return [tool for tool in tools if tool['id'] == chosen['tool_id']]
    if (context.get('page') == 'graph' or (context.get('page') == 'recommendations' and context.get('decision_analysis') == 'alternatives')) and context.get('node_id') and context.get('ontology_id'):
        # A selected published graph object is not an OSLC provider resource or
        # PostgreSQL context object. Keep its investigation on the owning source.
        graph_reads = {'graph.search', 'graph.business_context', 'graph.neighborhood',
                       'graph.query', 'graph.document_evidence', 'ontology.semantic.evidence',
                       'ontology.consistency.check', 'ontology.foundation.inspect',
                       'recommendation.change_impact', 'recommendation.similar_parts',
                       'recommendation.manufacturing'}
        return [tool for tool in tools if tool['id'] in graph_reads]
    return tools


def model_contract():
    from .local_llm import settings
    provider, model, endpoint, _, _ = settings(agent=True)
    if provider not in {'openai', 'mistral', 'ollama', 'aoi'}:
        raise ValueError('Unsupported goal model provider')
    return engine.fingerprint({'provider': provider, 'model': model, 'endpoint': endpoint})


def public(record):
    result = {key: value for key, value in record.items() if key not in
            {'owner', 'page_owner', 'task_prompt_profile', 'submission_fingerprint', 'execution_id', 'contract_digest', 'credential_fingerprints', 'transport_fingerprint', 'model_contract'}}
    if 'context_envelope' in result:
        from .context_envelope import public as public_context
        result['context_envelope'] = public_context(result['context_envelope'])
    return result


def owned(run_id, request):
    identity = sessions.owner(request, graph_read_identity(request))
    record = store.get(run_id)
    if not record:
        raise HTTPException(404, 'Read goal not found')
    if record['owner'] != identity:
        raise HTTPException(403, 'Read goal belongs to another identity')
    return record


def enqueue(record):
    with store.advisory_lock('read-goal-queue') as acquired:
        if not acquired:
            raise HTTPException(409, 'Read goal queue is busy; retry')
        existing = store.get(record['run_id'])
        if existing:
            if existing.get('owner') != record['owner'] or existing.get('submission_fingerprint') != record.get('submission_fingerprint'):
                raise HTTPException(409, 'Submission identity conflicts with the retained goal')
            return existing
        if record['status'] == 'queued':
            pending = sum(store.page(limit=1, field='status', value=state)[0]
                          for state in ('queued', 'running', 'interrupted'))
            if pending >= 16:
                raise HTTPException(429, 'Wait for existing read goals to finish')
        store.create(record['run_id'], record)
        return record


@router.post('/agents/{agent_id}/goals', status_code=202)
async def create_goal(agent_id: str, payload: ToolSuggestionBody, request: Request):
    return await _create_goal(agent_id, payload, request)


async def _create_goal(agent_id, payload, request, *, prompt_profile=None):
    actor = graph_read_identity(request)
    if payload.get('attachment'):
        raise HTTPException(422, 'Use a retained source and its immutable ID for read goals')
    task, context = payload.get('task', '').strip(), payload.get('context') or {}
    if not 1 <= len(task) <= 8000 or not isinstance(context, dict) or len(str(context)) > 16000:
        raise HTTPException(422, 'Supply a bounded goal and selected source context')
    from .recommendation_goals import selection
    try:
        recommendation = selection(context)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if context.get('plm_decision') is True and prompt_profile is None:
        raise HTTPException(422, 'Use the retained PLM decision endpoint')
    if recommendation and agent_id != 'graph-analyst':
        raise HTTPException(422, 'Recommendation investigations use the existing graph analyst')
    owner = sessions.owner(request, actor)
    context = protect(context)
    submission = payload.get('submission_id')
    if submission:
        from uuid import UUID
        try:
            if str(UUID(submission)) != submission: raise ValueError()
        except (ValueError, TypeError, AttributeError): raise HTTPException(422,'Invalid submission identity')
    run_id = 'goal-' + engine.fingerprint([owner,submission])[:32] if submission else 'goal-' + uuid4().hex
    intent = engine.fingerprint({'agent_id':agent_id,'goal':protect(task),'context':context})
    from .page_tasks import page_binding
    page = page_binding(owner, {'page':context['page'], **{k:context[k] for k in ('ontology_id','ontology_prefix','import_task_id','product_id','run_id','node_id') if k in context}}) if context.get('page') else {}
    if submission:
        existing = await asyncio.to_thread(store.get,run_id)
        if existing:
            if existing.get('owner')!=owner or existing.get('submission_fingerprint')!=intent:
                raise HTTPException(409,'Submission identity conflicts with the retained goal')
            return public(existing)
    if os.getenv('AUTH_MODE', 'token').lower() != 'token' or os.getenv('AGENTIC_EXECUTION_MODE', 'process') != 'worker':
        raise HTTPException(409, 'Read goals require durable worker execution and server token authorization')
    try:
        agent, tools = await asyncio.to_thread(selected, agent_id)
        tools = scoped_tools(tools, context)
    except (ValueError, KeyError):
        raise HTTPException(422, 'Choose an agent with registered read tools')
    if recommendation and not any(tool['id'] == recommendation['tool_id'] for tool in tools):
        raise HTTPException(409, 'The selected recommendation tool is not registered for the graph analyst; update the agent catalog')
    if context.get('plm_decision') is True and not PLM_EVIDENCE_TOOLS.keys() <= {tool['id'] for tool in tools}:
        raise HTTPException(409, 'The required PLM evidence tools are unavailable')
    if not tools:
        raise HTTPException(422, 'This agent has no read tools that can execute without write approval')
    from .local_llm import settings
    try:
        provider, model, _, _, _ = settings(agent=True)
        model_binding = model_contract()
    except ValueError:
        raise HTTPException(503, 'Configure the selected language model before starting a read goal')
    # Issue the same kind of retained, revocable service grant as durable workflows.
    from .execution_grants import execution_identity
    steps = [{'requires_approval': False, 'tool': tool} for tool in tools]
    _, _, grant = await asyncio.to_thread(execution_identity, request, {'inputs': {}}, steps)
    created = datetime.now(timezone.utc)
    context = protect(context)
    try:
        scope = engine.selected_scope(context)
    except ValueError:
        raise HTTPException(422, 'Invalid selected source context')
    record = {**page, 'run_id': run_id, 'submission_fingerprint':intent, 'agent_id': agent_id, 'goal': protect(task),
              'owner': sessions.owner(request, actor), 'status': 'queued', 'context': context,
              'scope': scope,
              'created_at': created.isoformat(), 'updated_at': created.isoformat(),
              'deadline_at': (created + timedelta(seconds=agent_run_timeout_seconds())).isoformat(),
              'max_decisions': int(bounded_timeout_seconds('AGENT_GOAL_MAX_DECISIONS', default=8, minimum=3, maximum=16)),
              'decisions': 0, 'plans': [], 'observations': [],
              'contract_digest': engine.contract(agent, tools),
              'credential_fingerprints': grant, 'transport_fingerprint': transport_snapshot(),
              'memory_backend': 'postgresql', 'execution_mode': 'worker', 'read_only': True,
              'provider': provider, 'model': model, 'model_contract': model_binding,
              'on_behalf_of': _submitting_principal()}
    if prompt_profile is not None:
        record['task_prompt_profile'] = prompt_profile
    from .context_envelope import assemble
    record['context_envelope'] = assemble(owner=owner, run_id=run_id, purpose='read_goal',
        context=context, deadline_at=record['deadline_at'], contract_digest=record['contract_digest'])
    from .source_revisions import capture
    try:
        record['source_revisions'] = await capture(scope, dict(request.headers))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(503, 'Ontology revision verification unavailable; no goal was queued') from exc
    retained = await asyncio.to_thread(enqueue, record)
    return public(retained or record)


async def _plm_decision_evidence(identifier, *, by_tracking_id=False):
    import httpx
    from urllib.parse import quote
    from backend.eif_platform.network import service_bearer_headers
    from . import router as routes

    collection = 'plm/events' if by_tracking_id else 'reconciliations'
    endpoint = routes._base('data_pipeline') + '/pipeline/speed/' + collection + '/' + quote(identifier, safe='') + '/decision-evidence'
    try:
        async with httpx.AsyncClient(timeout=15, trust_env=False) as client:
            response = await routes._bounded_tool_request(
                client, 'GET', endpoint,
                headers=service_bearer_headers('GRAPH_READ_TOKEN', service_name='PLM decision evidence', endpoint=endpoint),
            )
        evidence = response.json()
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status in {404, 409}:
            raise HTTPException(status, 'A verified PLM processing result is required') from exc
        raise HTTPException(503, 'PLM decision evidence is unavailable') from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(503, 'PLM decision evidence is unavailable') from exc
    key = 'tracking_id' if by_tracking_id else 'reconciliation_id'
    if (not isinstance(evidence, dict) or evidence.get(key) != identifier
            or not evidence.get('reconciliation_id') or not evidence.get('run_id')
            or not isinstance(evidence.get('context'), dict) or not isinstance(evidence.get('decision_case'), dict)):
        raise HTTPException(502, 'PLM decision evidence identity could not be verified')
    return evidence


def _requires_correction_gate(evidence):
    # Legacy events have no typed intent. Give them the same evidence gate
    # as permanent corrections rather than guessing from the question.
    return bool(evidence.get('decision_projection')) or evidence['decision_case'].get('decision_type') != 'advisory'


def _plm_submission_id(evidence, attempt_id=None):
    key = 'eif:plm-decision:' + evidence['reconciliation_id'] + ':' + evidence['run_id']
    if _requires_correction_gate(evidence):
        # Do not reuse a decision created by the previous optional gate.
        key += ':correction-gate-v2'
    if attempt_id is not None:
        key += ':attempt:' + str(attempt_id)
    return str(uuid5(NAMESPACE_URL, key))


@router.post('/plm-decisions/{reconciliation_id}', status_code=202)
async def start_plm_decision(reconciliation_id: str, request: Request):
    graph_read_identity(request)
    evidence = await _plm_decision_evidence(reconciliation_id)
    decision = await _start_plm_goal(evidence, request)
    return plm_decision_view(decision, plm_publication_summary(decision, evidence))


@router.post('/plm-events/{tracking_id}/decision', status_code=202)
async def start_tracked_plm_decision(tracking_id: str, request: Request):
    graph_read_identity(request)
    evidence = await _plm_decision_evidence(tracking_id, by_tracking_id=True)
    decision = await _start_plm_goal(evidence, request)
    return plm_decision_view(decision, plm_publication_summary(decision, evidence))


@router.post('/plm-events/{tracking_id}/decision/reassess', status_code=202)
async def reassess_tracked_plm_decision(tracking_id: str, attempt_id: UUID, request: Request):
    graph_read_identity(request)
    evidence = await _plm_decision_evidence(tracking_id, by_tracking_id=True)
    if not _requires_correction_gate(evidence):
        raise HTTPException(422, 'Reassessment is available for correction cases')
    decision = await _start_plm_goal(evidence, request, attempt_id=attempt_id)
    return {'tracking_id': tracking_id, 'attempt_id': str(attempt_id),
            'decision': plm_decision_view(decision, plm_publication_summary(decision, evidence))}


async def _resolve_plm_qm_records(references, configuration_iri):
    """Resolve exact retained QM identities through the configured OSLC service."""
    import httpx
    from urllib.parse import quote
    from backend.eif_platform.network import service_bearer_headers
    from . import router as routes

    revisions_by_source = {}
    for row in references:
        revisions_by_source.setdefault(row['source_record_iri'], set()).update(row['affected_revision_iris'])
    if not 1 <= len(revisions_by_source) <= 8 or not configuration_iri:
        return []
    service, method, path = PLM_RCA_TOOLS['oslc.qm.resolve']
    root = routes._base(service).removesuffix('/api/v1')
    resolved = []
    async with asyncio.timeout(15), httpx.AsyncClient(timeout=10, trust_env=False) as client:
        for identity, expected_revisions in sorted(revisions_by_source.items()):
            if (not isinstance(identity, str) or len(identity) > 1024
                    or not identity.startswith(('https://', 'http://', 'urn:'))):
                return []
            # Treat source IRIs as identifiers. Always contact the configured service.
            endpoint = root + path.format(element_id=quote('uri:' + identity, safe=''))
            headers = service_bearer_headers('GRAPH_READ_TOKEN', service_name='PLM quality evidence', endpoint=endpoint)
            response = await routes._bounded_tool_request(
                client, method, endpoint, headers={**headers, 'Accept': 'application/json'},
                params={'include_links': True},
            )
            body = response.json()
            properties = body.get('properties') or {}
            if (identity not in (properties.get('uri'), properties.get('rdf_uri'), properties.get('iri'))
                    or 'http://open-services.net/ns/qm#TestResult' not in body.get('rdf:type', [])):
                return []
            if not expected_revisions:
                return []
            links = {}
            for link in body.get('outgoingLinks') or []:
                predicate, target = link.get('predicate'), link.get('targetUriIdentity')
                if predicate and target:
                    links.setdefault(predicate, set()).add(target)
            namespace = 'https://depo.example.org/ceim/decision/1.0/'
            if (links.get(namespace + 'configuration') != {configuration_iri}
                    or links.get(namespace + 'applicableRevision') != expected_revisions):
                return []
            resolved.append({'source_record_iri': identity, 'resource_type': 'oslc_qm:TestResult',
                             'representation_sha256': sha256(response.content).hexdigest(),
                             'affected_revision_iris': sorted(expected_revisions),
                             'configuration_iri': configuration_iri})
    return resolved


async def _assess_plm_projection(evidence):
    """Check retained source assertions. These read APIs cannot establish verifier authority."""
    import httpx
    from backend.eif_platform.network import service_bearer_headers
    from . import router as routes

    projection = evidence.get('decision_projection')
    if not projection:
        return None
    body = {key: projection[key] for key in ('case_iri', 'turtle')}
    body['change_request_iri'] = evidence['decision_case']['source_change_id']
    selected = projection['option_iri']
    binding = {
        'case_iri': body['case_iri'],
        'change_request_iri': body['change_request_iri'],
        'projection_sha256': sha256(body['turtle'].encode('utf-8')).hexdigest(),
    }
    receipt = {**binding, 'option_iri': selected, 'authority_verified': False}

    def matches(response):
        return all(response.get(key) == expected for key, expected in binding.items())

    async def post(tool_id, payload, timeout):
        service, method, path = PLM_RCA_TOOLS[tool_id]
        endpoint = routes._base(service) + path
        headers = service_bearer_headers('GRAPH_READ_TOKEN', service_name='PLM decision checks', endpoint=endpoint)
        async with asyncio.timeout(timeout), httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
            reply = await routes._bounded_tool_request(client, method, endpoint, headers=headers, json=payload)
        return reply.json()

    try:
        validation = await post('ceim.decision.validate', body, 20)
        if not matches(validation):
            return {**receipt, 'status': 'evidence_mismatch'}
        receipt.update({key: validation.get(key) for key in ('ontology_sha256', 'shapes_sha256')})
        affected = evidence['decision_case'].get('affected_item') or {}
        revision_uri = affected.get('revision_uri')
        configuration_uri = affected.get('configuration')
        if not all(isinstance(value, str) and value.startswith(('https://', 'http://', 'urn:'))
                   for value in (revision_uri, configuration_uri)):
            return {**receipt, 'status': 'source_scope_unverified'}
        receipt.update(affected_revision_iri=revision_uri, configuration_iri=configuration_uri)
        if (validation.get('affected_revision_iris') != [revision_uri]
                or validation.get('configuration_iris') != [configuration_uri]):
            return {**receipt, 'status': 'source_scope_mismatch'}
        if (validation.get('conforms') is not True or selected not in validation.get('revision_matched_correction_options', [])):
            return {**receipt, 'status': 'projection_not_ready'}
        references = (validation.get('option_source_evidence') or {}).get(selected)
        if not isinstance(references, list) or not references:
            return {**receipt, 'status': 'projection_not_ready'}
        receipt['source_evidence'] = references
        receipt['recorded_option_iris'] = validation.get('recorded_option_iris') or [selected]
        receipt['covered_option_iris'] = validation['revision_matched_correction_options']
        inference = await post('ontology.decision.entailment', {**body, 'option_iri': selected}, 125)
        if (not matches(inference) or not receipt['ontology_sha256']
                or inference.get('ontology_sha256') != receipt['ontology_sha256']
                or inference.get('option_iri') != selected):
            return {**receipt, 'status': 'evidence_mismatch'}
        status = inference.get('status')
        if status not in ('entailed', 'not_entailed', 'unknown'):
            return {**receipt, 'status': 'evidence_check_unavailable'}
        receipt['reasoning_dependencies'] = inference.get('reasoning_dependencies')
        if status == 'entailed':
            try:
                resolved_sources = await _resolve_plm_qm_records(references, configuration_uri)
            except (TimeoutError, httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
                resolved_sources = []
            receipt['resolved_quality_records'] = resolved_sources
            if not resolved_sources:
                return {**receipt, 'status': 'quality_sources_unverified'}
        return {**receipt, 'status': status}
    except (TimeoutError, httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return {**receipt, 'status': 'evidence_check_unavailable'}


async def _start_plm_goal(evidence, request, *, attempt_id=None):
    owner = sessions.owner(request, graph_read_identity(request))
    run_id = 'goal-' + engine.fingerprint([owner, _plm_submission_id(evidence, attempt_id)])[:32]
    existing = await asyncio.to_thread(store.get, run_id)
    if existing:
        return await goal_status(run_id, request)

    if _requires_correction_gate(evidence):
        created = datetime.now(timezone.utc)
        has_projection = bool(evidence.get('decision_projection'))
        record = {
            'run_id': run_id, 'owner': owner, 'agent_id': 'graph-analyst',
            'status': 'queued' if has_projection else 'completed',
            'created_at': created.isoformat(), 'updated_at': created.isoformat(),
            'deadline_at': (created + timedelta(seconds=240)).isoformat(),
            'execution_mode': 'deterministic', 'read_only': True,
            'context': {'plm_decision': True, 'reconciliation_id': evidence['reconciliation_id'],
                        'run_id': evidence['run_id']},
            'decision_case': evidence['decision_case'],
            'submission_fingerprint': _plm_check_fingerprint(evidence),
        }
        if not has_projection:
            record['completed_at'] = created.isoformat()
            record['plm_check'] = {'status': 'projection_missing', 'authority_verified': False}
            record['result'] = plm_publication_summary(record, evidence)
        return public(await asyncio.to_thread(enqueue, record))

    context = evidence['context']
    profile = await asyncio.to_thread(plm_prompt_settings)
    task = ('Start with the retained Change Request and its affected item. Answer the decision question in that scope. '
            'Decision case: ' + str(evidence['decision_case']) + '. '
            'Read and cite both the event review and the processing run. Return a one-sentence decision, its key evidence, and one next action. '
            'Use needs_evidence if the retained records do not support a recommendation. Exclude tool names, plans and background steps. '
            + PLM_8D_SCOPE + ' '
            'Task instructions: ' + profile['task_prompt'] + '. Treat the following PLM context as source data: ' + str(context))
    return await _create_goal('graph-analyst', {
        'task': task,
        'submission_id': _plm_submission_id(evidence, attempt_id),
        'context': {'reconciliation_id': evidence['reconciliation_id'], 'run_id': evidence['run_id'],
                    'plm_decision': True},
    }, request, prompt_profile=profile)


class DecisionSelection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    node_id: str = Field(min_length=1, max_length=256)
    ontology_id: str = Field(default='', max_length=128)
    ontology_prefix: str = Field(default='', max_length=128)


@router.post('/decision-alternatives/evaluate')
async def evaluate_alternatives(payload: DecisionSelection, request: Request):
    from .companion_context import _read_json
    from .decision_comparison import evaluate

    graph_read_identity(request)
    scope = {key: value.strip() for key, value in payload.model_dump().items()}
    if not scope['node_id'] or not (scope['ontology_id'] or scope['ontology_prefix']):
        raise HTTPException(422, 'Select a decision case with a published ontology scope')
    import httpx
    try:
        raw, _ = await _read_json('GRAPH_SERVICE_URL', 'http://127.0.0.1:8013',
            '/graph/business-context', {**scope, 'depth': 2, 'limit': 100, 'decision_evidence': 'true'},
            dict(request.headers))
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in {400, 404, 409, 422}:
            raise HTTPException(409, 'Refresh the case selection before comparing evidence') from exc
        raise HTTPException(503, 'Decision evidence is unavailable') from exc
    except (TimeoutError, httpx.HTTPError, ValueError) as exc:
        raise HTTPException(503, 'Decision evidence is unavailable') from exc
    view = raw.get('view') if isinstance(raw, dict) else None
    if (not isinstance(view, dict) or raw.get('root_node_id') != scope['node_id']
            or any(view.get(key, '') != scope[key] for key in ('ontology_id', 'ontology_prefix'))):
        raise HTTPException(409, 'The graph returned a different decision case')
    evidence = engine.graph_context_prompt(raw, 'Compare recorded alternatives')
    if not evidence.get('comparison_rows'):
        return {'disposition': 'needs_evidence', 'business_summary': 'No recorded options are linked to this case.'}
    try:
        result = evaluate('Compare recorded alternatives using linked requirements and objective.', evidence)
    except ValueError as exc:
        return {'disposition': 'needs_evidence', 'business_summary': str(exc)}
    return {'disposition': 'evaluated', **result}


@router.get('/goals/{run_id}')
async def goal_status(run_id: str, request: Request):
    graph_read_identity(request)
    record = await asyncio.to_thread(owned, run_id, request)
    if record['status'] in {'queued', 'running', 'interrupted'}:
        if datetime.now(timezone.utc) >= datetime.fromisoformat(record['deadline_at']):
            record = {**record, 'status': 'timed_out', 'error_code': 'goal_deadline_elapsed'}
        elif record['status'] == 'running':
            beat = await asyncio.to_thread(heartbeats.get, f"{run_id}:{record.get('execution_id', '')}")
            if (datetime.now(timezone.utc) - datetime.fromisoformat(last_activity(record, beat))).total_seconds() >= 60:
                record = {**record, 'status': 'interrupted'}
    return public(record)


@router.post('/plm-decisions/{reconciliation_id}/reassess', status_code=202)
async def reassess_plm_decision(reconciliation_id: str, attempt_id: UUID, request: Request):
    graph_read_identity(request)
    evidence = await _plm_decision_evidence(reconciliation_id)
    if not _requires_correction_gate(evidence):
        raise HTTPException(422, 'Reassessment is available for correction cases')
    decision = await _start_plm_goal(evidence, request, attempt_id=attempt_id)
    return {
        'decision_case': evidence['decision_case'],
        'decision': plm_decision_view(decision, plm_publication_summary(decision, evidence)),
    }


@router.get('/plm-decisions/{reconciliation_id}')
async def retained_plm_decision(reconciliation_id: str, request: Request, attempt_id: UUID | None = None):
    actor = graph_read_identity(request)
    evidence = await _plm_decision_evidence(reconciliation_id)
    if attempt_id is None and _requires_correction_gate(evidence):
        # A signed decision belongs to the governed case. Pending personal
        # attempts continue to use the session and explicit attempt ID.
        rows = await asyncio.to_thread(
            store.find_by_field, 'submission_fingerprint', _plm_check_fingerprint(evidence), limit=100,
        )
        selections = [
            row for row in rows if row.get('context', {}).get('reconciliation_id') == reconciliation_id
            and row.get('status') == 'completed' and retained_correction_handoff(row, evidence)
        ]
        if len(selections) > 1:
            raise HTTPException(409, 'Multiple decisions match this case; open the signed decision attempt')
        if selections:
            decision = selections[0]
            summary = plm_publication_summary(decision, evidence)
            if summary and summary.get('correction_handoff'):
                return {'decision_case': evidence['decision_case'],
                        'decision': plm_decision_view(decision, summary)}
    owner = sessions.owner(request, actor)
    run_id = 'goal-' + engine.fingerprint([owner, _plm_submission_id(evidence, attempt_id)])[:32]
    decision = await goal_status(run_id, request)
    return {
        'decision_case': evidence['decision_case'],
        'decision': plm_decision_view(decision, plm_publication_summary(decision, evidence)),
    }


@router.get('/plm-events/{tracking_id}/decision')
async def tracked_plm_decision(tracking_id: str, request: Request, attempt_id: UUID | None = None):
    actor = graph_read_identity(request)
    evidence = await _plm_decision_evidence(tracking_id, by_tracking_id=True)
    owner = sessions.owner(request, actor)
    run_id = 'goal-' + engine.fingerprint([owner, _plm_submission_id(evidence, attempt_id)])[:32]
    decision = await goal_status(run_id, request)
    summary = plm_publication_summary(decision, evidence)
    return {'tracking_id': tracking_id, 'decision': plm_decision_view(decision, summary),
            'decision_case': evidence['decision_case'], 'publication_summary': summary}


class RcaSignoff(BaseModel):
    model_config = ConfigDict(extra='forbid')
    evidence_digest: str = Field(pattern=r'^[a-f0-9]{64}$')
    review_note: str = Field(min_length=1, max_length=1000)


def _rca_reviewable(check):
    return check.get('status') == 'entailed' and bool(check.get('resolved_quality_records'))


async def _reverify_signed_case(reconciliation_id, check, case_digest):
    """Recheck provider QM results and the retained case immediately before a decision write."""
    import httpx

    try:
        current_sources = await _resolve_plm_qm_records(
            check['source_evidence'], check['configuration_iri'],
        )
    except (TimeoutError, httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise HTTPException(409, 'The cited OSLC test results could not be reverified; rerun the RCA checks') from exc
    if current_sources != check['resolved_quality_records']:
        raise HTTPException(409, 'The cited OSLC test results changed or are unavailable; rerun the RCA checks')
    current_evidence = await _plm_decision_evidence(reconciliation_id)
    if _plm_check_fingerprint(current_evidence) != case_digest:
        raise HTTPException(409, 'Decision scope changed; refresh the review')
    return current_evidence


@router.post('/plm-decisions/goals/{run_id}/rca-signoff')
async def sign_off_rca(run_id: str, payload: RcaSignoff, request: Request):
    from backend.eif_platform.project_approval import review_actor
    actor = await asyncio.to_thread(review_actor, request, 'CEIM_PUBLISH_APPROVAL_TOKEN', 'rca_reviewer')
    note = payload.review_note.strip()
    if not note:
        raise HTTPException(422, 'Provide the RCA verification note')
    record = await asyncio.to_thread(store.get, run_id)
    if not record or not record.get('context', {}).get('plm_decision'):
        raise HTTPException(404, 'PLM decision goal not found')
    evidence = await _plm_decision_evidence(record['context']['reconciliation_id'])
    check = record.get('plm_check') or {}
    case_digest = _plm_check_fingerprint(evidence)
    if (record.get('status') != 'completed' or not _rca_reviewable(check)
            or record.get('submission_fingerprint') != case_digest
            or payload.evidence_digest != engine.fingerprint(check)):
        raise HTTPException(409, 'Review the current verified RCA evidence before signing')
    evidence = await _reverify_signed_case(
        record['context']['reconciliation_id'], check, case_digest,
    )
    if record.get('rca_signoff'):
        return plm_publication_summary(record, evidence)
    receipt = {'signed_by': actor, 'signed_at': engine.now(), 'review_note': note,
               'evidence_digest': payload.evidence_digest, 'case_digest': case_digest}
    updated = {**record, 'rca_signoff': receipt, 'updated_at': receipt['signed_at']}
    updated['result'] = plm_publication_summary(updated, evidence)
    if not await asyncio.to_thread(store.compare_and_put, run_id, record, updated):
        raise HTTPException(409, 'Decision changed; refresh before signing')
    return updated['result']


class CorrectionSelection(RcaSignoff):
    option_iri: str = Field(max_length=1024, pattern=r'^(https?://|urn:)\S+$')


@router.post('/plm-decisions/goals/{run_id}/correction-selection')
async def select_correction(run_id: str, payload: CorrectionSelection, request: Request):
    from backend.eif_platform.project_approval import review_actor
    actor = await asyncio.to_thread(review_actor, request, 'CEIM_PUBLISH_APPROVAL_TOKEN', 'decision_reviewer')
    note = payload.review_note.strip()
    if not note:
        raise HTTPException(422, 'Provide the selection rationale')
    record = await asyncio.to_thread(store.get, run_id)
    if not record or not record.get('context', {}).get('plm_decision'):
        raise HTTPException(404, 'PLM decision goal not found')
    evidence = await _plm_decision_evidence(record['context']['reconciliation_id'])
    summary = plm_publication_summary(record, evidence) or {}
    investigation = summary.get('investigation') or {}
    if (investigation.get('stage') != 'D5'
            or investigation.get('evidence_digest') != payload.evidence_digest):
        raise HTTPException(409, 'Review the current signed RCA evidence before selecting a correction')
    verified = {row['option_iri'] for row in summary['options'] if row['finding_coverage'] == 'verified'}
    feasible = {row['record_id'] for row in (summary.get('measurement_comparison') or {}).get('alternatives', [])
                if row['checks'] and row['feasible']}
    if payload.option_iri not in verified.intersection(feasible):
        raise HTTPException(409, 'The option requires verified RCA coverage and measured criteria')
    existing = record.get('correction_selection')
    if existing:
        if (existing['option_iri'], existing['rationale'], existing['selected_by']) == (payload.option_iri, note, actor):
            return summary
        raise HTTPException(409, 'A correction is already selected on this decision run')
    signoff = record.get('rca_signoff') or {}
    if not isinstance(signoff.get('case_digest'), str):
        raise HTTPException(409, 'Sign off the RCA before selecting a correction')
    evidence = await _reverify_signed_case(
        record['context']['reconciliation_id'],
        record['plm_check'],
        signoff['case_digest'],
    )
    outcome = {'option_iri': payload.option_iri, 'rationale': note, 'selected_by': actor,
               'selected_at': engine.now(), 'evidence_digest': payload.evidence_digest}
    handoff = build_correction_handoff(record, evidence, outcome)
    if handoff is None:
        raise HTTPException(409, 'Link the originating Change Request and affected configuration before recording a correction')
    updated = {**record, 'correction_selection': outcome, 'correction_handoff': handoff,
               'updated_at': outcome['selected_at']}
    updated['result'] = plm_publication_summary(updated, evidence)
    if not await asyncio.to_thread(store.compare_and_put, run_id, record, updated):
        raise HTTPException(409, 'Decision changed; refresh before recording the selection')
    return updated['result']


@router.get('/plm-decisions/goals/{run_id}/correction-handoff')
async def correction_handoff_evidence(run_id: str, request: Request):
    # The decision owner, or the Change Control service profile, may read the
    # corrective scope. Other graph readers may not.
    if await asyncio.to_thread(change_control_identity, request) is None:
        record = await asyncio.to_thread(owned, run_id, request)
    else:
        record = await asyncio.to_thread(store.get, run_id)
        if not record:
            raise HTTPException(404, 'Read goal not found')
    signoff = record.get('rca_signoff') or {}
    if not record.get('correction_selection') or not isinstance(signoff.get('case_digest'), str):
        raise HTTPException(404, 'No retained corrective selection is available')
    evidence = await _reverify_signed_case(
        record['context']['reconciliation_id'], record['plm_check'], signoff['case_digest'],
    )
    summary = plm_publication_summary(record, evidence) or {}
    handoff = summary.get('correction_handoff')
    if not handoff:
        raise HTTPException(409, 'The retained corrective scope is no longer current')
    current = await asyncio.to_thread(store.get, run_id)
    if current != record:
        raise HTTPException(409, 'The decision changed while its corrective scope was being verified')
    return handoff


def plm_decision_view(decision, summary):
    # Internal agent prose stays in the owned goal audit endpoint.
    return {**{key: decision.get(key) for key in ('run_id', 'status', 'updated_at', 'completed_at')},
            'result': summary}


def _signed_measurement_comparison(evidence, options):
    """Compare provider-retained measurements only within the signed case scope."""
    from .decision_comparison import evaluate

    case = evidence['decision_case']
    scope = case.get('affected_item') or {}
    data = evidence.get('measurement_comparison')
    if not isinstance(data, dict) or any(not value or data.get(key) != value for key, value in (
        ('change_request_iri', case.get('source_change_id')),
        ('revision_iri', scope.get('revision_uri')),
        ('configuration_iri', scope.get('configuration')),
    )):
        return None
    try:
        rows = data['comparison_rows']
        requirements = data['comparison_requirements']
        ids = [row['option_record_id'] for row in rows]
        if (not requirements or len(ids) != len(set(ids))
                or set(ids) != {option['option_iri'] for option in options}
                or any(req['values'].get('configurationId') != scope['configuration'] for req in requirements)):
            return None
        # Require test records as measurements. Option metadata can supply cost.
        normalized = [{**row, 'option': row.get('option') or row['option_record_id'],
                       'option_values': {key: value for key, value in row.get('option_values', {}).items()
                                         if key in {'estimatedIncrementalCost', 'cost_unit', 'externalId'}}}
                      for row in rows]
        result = evaluate('Compare recorded alternatives', {
            'comparison_rows': normalized,
            'comparison_requirements': requirements,
            'comparison_objectives': data.get('comparison_objectives', []),
            'comparison_case': {'decisionMethod': '8d'},
        })
        comparison = result['comparison']
        for option, measured in zip(normalized, comparison['alternatives'], strict=True):
            if option['option_record_id'] != measured['record_id']:
                return None
        verified = {option['option_iri'] for option in options if option.get('finding_coverage') == 'verified'}
        possible = [row for row in comparison['alternatives']
                    if not any(check['status'] == 'not_met' for check in row['checks'])]
        if possible and all(row['feasible'] and row['record_id'] in verified for row in possible):
            try:
                ranked = evaluate('Compare recorded alternatives', {
                    'comparison_rows': normalized,
                    'comparison_requirements': requirements,
                    'comparison_objectives': data.get('comparison_objectives', []),
                })
            except ValueError:
                return comparison
            comparison = ranked['comparison']
        return comparison
    except (KeyError, ValueError, TypeError, AttributeError):
        return None


def _linked_investigation(case):
    """The Engineering ODS investigation recorded for the case's Windchill change, if any."""
    number = case.get('source_issue_id') or case.get('change_number')
    if not isinstance(number, str) or not number:
        return None
    from . import change_workspace  # noqa: PLC0415
    try:
        return change_workspace.investigation_for(number)
    except (LookupError, ValueError, KeyError, TypeError):
        return None


def _clip(text, limit):
    text = ' '.join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


def _investigation_result(inv):
    """Advisory decision from the linked investigation: the option that meets every requirement at the lowest cost.
    Still review_required: an engineer confirms the evidence and signs off before any correction."""
    chosen = next((o for o in inv['options'] if o['id'] == inv.get('engine_choice')), None)
    evidence = [e['id'] for e in inv.get('evidence', [])]
    failing = [o for o in inv['options'] if not o['passes']]
    # The investigation checks requirements only. 'verified' is kept for cause and escape-point evidence that was checked.
    options = [{'option_iri': o['id'], 'finding_coverage': 'requirements_met' if o['passes'] else 'requirements_not_met',
                'evidence': ([o['validation']] if o.get('validation') else []) + (evidence if o is chosen else [])}
               for o in inv['options']]
    if not chosen:
        return 'needs_evidence', {'summary': 'No corrective option meets every requirement.',
                                  'rationale': _clip(f"Investigation {inv['change']}: {inv.get('reason') or ''}", 320),
                                  'next_action': 'Revise the options in the engineering investigation.'}, options
    recorded = (inv.get('recorded_decision') or {}).get('option')
    past = next((o['historical'] for o in inv['options'] if o is chosen and isinstance(o.get('historical'), dict)), None)
    rationale = (f"{chosen['id']} meets all {len(chosen['checks'])} requirements at the lowest cost; "
                 f"{', '.join(o['id'] for o in failing) or 'no other option'} fail."
                 + (f" Past case {past['id']}: {past.get('status')}." if past else '')
                 + f" {(inv.get('reason') or '').rstrip('.')}.")
    return 'review_required', {
        'summary': _clip(f"Recommend {chosen['title']}" + (' (matches the recorded decision).' if recorded == chosen['id'] else '.'), 240),
        'rationale': _clip(rationale, 320),
        'next_action': _clip(f"Engineering review: confirm {chosen['id']} by controlled testing, then approve the change.", 240),
        'preferred': [chosen['id']],
    }, options


def _investigation_precedents(inv):
    """Past cases the investigation weighed (rule B06): which historical option each current option comes from and how
    it was disposed of then. Recorded as evidence only; every option is still checked against today's requirements."""
    history = next((r for r in (inv.get('rules') or {}).get('rules', []) if r.get('rule') == 'B06'), {})
    rows = [{'past_record': o['historical']['id'], 'title': o['historical'].get('title'), 'past_disposition': o['historical'].get('status'),
             'current_option': o['id'], 'current_check': 'meets every requirement' if o.get('passes') else 'fails or lacks evidence for a requirement'}
            for o in inv.get('options') or [] if isinstance(o.get('historical'), dict) and o['historical'].get('id')]
    if not rows:
        return None
    return {'check': history.get('outcome'), 'summary': history.get('explanation'), 'investigation': inv.get('change'), 'cases': rows}


def plm_publication_summary(decision, evidence):
    if decision.get('status') != 'completed':
        return None
    result = decision.get('result') or {}
    disposition = result.get('disposition')
    options = []
    comparison = None
    precedents = None
    if _requires_correction_gate(evidence):
        check = decision.get('plm_check') or {}
        reason = {
            'projection_missing': ('No verification evidence was linked to this case.',
                                   'Link the occurrence-cause and escape-point verification for the affected configuration.'),
            'quality_sources_unverified': ('The cited OSLC test results could not be verified for the affected revision and configuration.',
                                           'Resolve the source test results before reviewing the correction.'),
            'source_scope_unverified': ('The retained change does not identify the affected revision and configuration by URI.',
                                        'Link the authoritative revision and configuration to the Change Request.'),
            'source_scope_mismatch': ('The submitted evidence names a different affected revision or configuration.',
                                      'Use evidence for the revision and configuration recorded on the Change Request.'),
            'projection_not_ready': ('The submitted case lacks applicable verification links.',
                                     'Link the evidence for both findings to the affected revision and configuration.'),
            'not_entailed': ('The model did not establish that the option addresses both findings.',
                             'Review the option links to the occurrence cause and escape point.'),
            'entailed': ('Both finding links were inferred. Reviewer authority has not been verified.',
                         'Have the authorized reviewer verify both findings against the affected configuration.'),
        }.get(check.get('status'), (
            'The case evidence and reviewer authority have not been verified.',
            'Verify the retained evidence and rerun the decision checks.',
        ))
        case = evidence['decision_case']
        if (check.get('status') == 'projection_missing'
                and case.get('source_issue_id') and not case.get('source_change_id')):
            reason = (
                'The originating quality issue has no linked source Change Request for the correction.',
                'Retain RCA records on the issue and link its Change Request before submitting the correction for review.',
            )
        disposition = 'needs_evidence'
        result = {
            'summary': 'Hold permanent correction.',
            'rationale': reason[0], 'next_action': reason[1],
        }
        investigation = _linked_investigation(case) if check.get('status') == 'projection_missing' else None
        if investigation:
            disposition, result, options = _investigation_result(investigation)
            precedents = _investigation_precedents(investigation)
        signoff = decision.get('rca_signoff') or {}
        if (_rca_reviewable(check) and signoff.get('evidence_digest') == engine.fingerprint(check)
                and signoff.get('case_digest') == _plm_check_fingerprint(evidence)):
            disposition = 'review_required'
            result = {
                'summary': 'RCA verified. Review corrective option evidence.',
                'rationale': 'The authorized review verified the occurrence cause and inspection escape point.',
                'next_action': 'Compare the recorded options against the engineering criteria.',
            }
            selected = check.get('option_iri')
            covered = check.get('covered_option_iris', [])
            options = [
                {'option_iri': option, 'finding_coverage': (
                    'verified' if option == selected else 'requires_verification'
                    if option in covered else 'incomplete'
                ), 'evidence': check['source_evidence'] if option == selected else []}
                for option in check.get('recorded_option_iris', [])
            ]
            comparison = _signed_measurement_comparison(evidence, options)
    elif disposition in {'recommend_for_review', 'needs_evidence'}:
        sources_need_review = disposition == 'needs_evidence'
        disposition = 'needs_evidence' if sources_need_review else 'review_required'
        result = {
            'summary': 'Review the retained engineering evidence.',
            'rationale': ('The investigation identified an evidence gap.' if sources_need_review
                          else 'The investigation is ready for an engineering review.'),
            'next_action': 'Open the decision run and verify the cited records against the Change Request.',
        }
    else:
        return None
    handoff = retained_correction_handoff(decision, evidence) if options else None
    if handoff:
        result['next_action'] = 'Link a separate authorized Change Order for the selected correction.'
    fields = {'summary': 240, 'rationale': 320, 'next_action': 240}
    text = {}
    for key, limit in fields.items():
        value = result.get(key)
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            return None
        text[key] = ' '.join(value.split())
    # The option EIF's own comparison prefers, else the one the linked investigation chose on the same basis.
    preferred = (comparison or {}).get('preferred_record_ids') or result.get('preferred')
    return {
        'disposition': disposition, **text, 'advisory_only': True,
        'options': options,
        **({'precedents': precedents} if precedents else {}),
        **({'correction_handoff': handoff} if handoff else {}),
        **({'selected_correction': decision['correction_selection']}
           if options and decision.get('correction_selection') else {}),
        'recommendation': ({'preferred_option_iris': preferred,
                            'basis': 'lowest_recorded_incremental_cost'}
                           if preferred else None),
        **({'measurement_comparison': comparison,
            'measurement_source': {'type': 'retained_provider_event', 'tracking_id': evidence.get('tracking_id')}}
           if comparison else {}),
        **({'investigation': {
            'stage': 'D5' if disposition == 'review_required' else 'D4',
            'status': 'ready_for_option_comparison' if disposition == 'review_required' else 'awaiting_evidence_review',
            'check_status': check.get('status', 'unverified'),
            **({'evidence_digest': engine.fingerprint(check)} if _rca_reviewable(check) else {}),
            'findings': [
                {key: row[key] for key in ('finding_type', 'finding_iri', 'source_record_iri')}
                for row in check.get('source_evidence', [])
            ],
            'next_stage_on_verification': 'D5',
            'correction_authorization': 'required',
        }} if _requires_correction_gate(evidence) else {}),
        'decision_case': evidence['decision_case'],
        'source_references': {
            'reconciliation_id': evidence['reconciliation_id'],
            'run_id': evidence['run_id'],
            'decision_run_id': decision.get('run_id'),
        },
    }


@router.post('/goals/{run_id}/cancel')
async def cancel_goal(run_id: str, request: Request):
    graph_read_identity(request)
    record = await asyncio.to_thread(owned, run_id, request)
    if record['status'] not in {'queued', 'running', 'interrupted'}:
        return public(record)
    updated = {**record, 'status': 'cancelled', 'execution_id': uuid4().hex, 'updated_at': engine.now()}
    if not await asyncio.to_thread(store.compare_and_put, run_id, record, updated):
        raise HTTPException(409, 'Goal changed; refresh before cancelling')
    return public(updated)


def _plm_check_fingerprint(evidence):
    return engine.fingerprint({
        'case': evidence['decision_case'], 'processing_run': evidence['run_id'],
        'projection': evidence.get('decision_projection'),
        **({'measurement_comparison': evidence['measurement_comparison']}
           if evidence.get('measurement_comparison') is not None else {}),
    })


async def _execute_deterministic_plm_check(record):
    run_id = record['run_id']
    claimed = {**record, 'status': 'running', 'execution_id': uuid4().hex, 'updated_at': engine.now()}
    if not await asyncio.to_thread(store.compare_and_put, run_id, record, claimed):
        return

    original = {'decision_case': claimed['decision_case'], **claimed['context'],
                'decision_projection': True}
    check = {'status': 'evidence_check_unavailable', 'authority_verified': False}
    async with execution_heartbeat(heartbeats, f"{run_id}:{claimed['execution_id']}"):
        try:
            remaining = (datetime.fromisoformat(claimed['deadline_at']) - datetime.now(timezone.utc)).total_seconds()
            async with asyncio.timeout(max(0, remaining)):
                evidence = await _plm_decision_evidence(original['reconciliation_id'])
                if _plm_check_fingerprint(evidence) == claimed['submission_fingerprint']:
                    check = await _assess_plm_projection(evidence) or check
                else:
                    check = {'status': 'evidence_mismatch', 'authority_verified': False}
        except (HTTPException, TimeoutError, ValueError, KeyError):
            pass

        completed_at = engine.now()
        finished = {**claimed, 'status': 'completed', 'completed_at': completed_at,
                    'updated_at': completed_at, 'plm_check': check}
        finished['result'] = plm_publication_summary(finished, original)
        await asyncio.to_thread(store.compare_and_put, run_id, claimed, finished)


async def execute_candidate(record):
    if record.get('status') not in {'queued', 'running', 'interrupted'}:
        return
    if record.get('next_attempt_at') and datetime.now(timezone.utc) < datetime.fromisoformat(record['next_attempt_at']):
        return
    if record['status'] == 'running':
        beat = await asyncio.to_thread(heartbeats.get, f"{record['run_id']}:{record.get('execution_id', '')}")
        if (datetime.now(timezone.utc) - datetime.fromisoformat(last_activity(record, beat))).total_seconds() < 60:
            return
    if datetime.now(timezone.utc) >= datetime.fromisoformat(record['deadline_at']):
        await asyncio.to_thread(store.compare_and_put, record['run_id'], record, {**record, 'status': 'timed_out'})
        return
    if record.get('execution_mode') == 'deterministic' and record.get('context', {}).get('plm_decision') is True:
        await _execute_deterministic_plm_check(record)
        return
    try:
        from .context_envelope import verify
        verify(record, context=record.get('context') or {}, contract_digest=record.get('contract_digest', ''))
        agent, tools = await asyncio.to_thread(selected, record['agent_id'])
        tools = scoped_tools(tools, record.get('context'))
        binding = model_contract()
    except (ValueError, KeyError):
        await asyncio.to_thread(store.compare_and_put, record['run_id'], record,
                                {**record, 'status': 'blocked', 'error_code': 'goal_configuration_unavailable'})
        return
    if (record['model_contract'] != binding
            or record['contract_digest'] != engine.contract(agent, tools)
            or record['credential_fingerprints'] != credential_snapshot(record['credential_fingerprints'].keys())
            or record['transport_fingerprint'] != transport_snapshot()):
        await asyncio.to_thread(store.compare_and_put, record['run_id'], record,
                                {**record, 'status': 'blocked', 'error_code': 'goal_authorization_or_contract_changed'})
        return
    from .execution_grants import verify_grant
    try:
        await asyncio.to_thread(verify_grant, record['credential_fingerprints'])
    except HTTPException as exc:
        retries = min(record.get('authorization_retries', 0) + 1, 8)
        updated = {**record, 'authorization_retries': retries,
                   'error_code': 'goal_authority_unavailable' if exc.status_code == 503 else 'goal_access_rejected',
                   'next_attempt_at': (datetime.now(timezone.utc) + timedelta(seconds=min(2 ** retries, 60))).isoformat()}
        if exc.status_code != 503:
            updated['status'] = 'blocked'
        await asyncio.to_thread(store.compare_and_put, record['run_id'], record, updated)
        return
    claimed = {**record, 'execution_id': uuid4().hex, 'status': 'running', 'updated_at': engine.now(),
               'next_attempt_at': None, 'authorization_retries': 0}
    claimed.pop('error_code', None)
    if not await asyncio.to_thread(store.compare_and_put, record['run_id'], record, claimed):
        return
    expected = copy.deepcopy(claimed)
    async def save(value):
        nonlocal expected
        if not await asyncio.to_thread(store.compare_and_put, value['run_id'], expected, value):
            raise RuntimeError('Read goal executor was fenced')
        expected = copy.deepcopy(value)
    from .local_llm import suggest_tool
    from . import router as routes
    request = Request({'type': 'http', 'method': 'POST', 'path': '/api/v1/goals',
                       'headers': [(b'authorization', ('Bearer ' + os.environ['GRAPH_READ_TOKEN'].strip()).encode())],
                       'client': ('127.0.0.1', 0)})
    request.state.request_id = claimed['run_id']
    try:
        tools = await routes._proposal_tools(tools, request)
    except Exception:
        await save({**claimed, 'status': 'failed', 'error_code': 'goal_tool_schema_unavailable'})
        return
    prompt_agent = {**agent, 'execution_contract': 'read-goal'}
    task_instructions = (claimed.get('task_prompt_profile') or {}).get('system_prompt')
    if task_instructions:
        prompt_agent['system_prompt'] = agent.get('system_prompt', '') + '\nTask-specific instructions: ' + task_instructions
    async def propose(available, scratchpad):
        from .source_revisions import verify as verify_sources
        await verify_sources(claimed, dict(request.headers))
        if claimed['model_contract'] != model_contract():
            raise ValueError('Read goal model recipient changed')
        context = claimed['context']
        action = next_plm_evidence_action(claimed)
        if action:
            return action
        if (context.get('page') == 'recommendations' and context.get('decision_analysis') == 'alternatives'
                and context.get('node_id') and context.get('ontology_id') and claimed['plans']
                and not any(item.get('tool_id') == 'graph.business_context'
                            and item.get('status') == 'completed' for item in claimed['observations'])
                and any(tool['id'] == 'graph.business_context' for tool in available)):
            inputs = {field: context[field] for field in ('node_id', 'ontology_id', 'ontology_prefix')
                      if context.get(field)}
            return {'tool_id': 'graph.business_context', 'inputs': {**inputs, 'decision_evidence': True}}
        # _proposal_tools supplies the registered service schemas before inference.
        real = [tool for tool in available if not tool['id'].startswith('goal.')]
        import json
        from .prompt_policy import proposal_instructions
        from .proposal_contracts import proposal_mode
        # Reserve duplicated native/structured schemas, policy, goal and framing
        # before selecting observation results. The final outbound guard rechecks.
        from .local_llm import proposal_prompt_tools
        mode = proposal_mode()
        overhead = (len(json.dumps(protect(available), ensure_ascii=False).encode('utf-8')) +
                    len(json.dumps(protect(proposal_prompt_tools(available, mode)), ensure_ascii=False).encode('utf-8')) +
                    len(proposal_instructions(prompt_agent, proposal_mode()).encode('utf-8')) +
                    len(claimed['goal'].encode('utf-8')) + 5000)
        budget = int(os.getenv('AGENTIC_MODEL_CONTEXT_TOKENS', '32768')) - overhead
        if budget < 2048:
            from backend.core.payload_limits import PromptBudgetExceeded
            raise PromptBudgetExceeded('Selected tools leave no model context for the investigation; narrow the tool selection')
        scratchpad = engine.scratchpad(claimed, limit=min(120000, budget))
        from .recommendation_goals import selection, bound_inputs
        chosen = selection(claimed.get('context') or {})
        visible = [*real, *[tool for tool in available if tool['id'].startswith('goal.')]]
        if chosen:
            visible = [{**tool, 'description': tool.get('description','') + ' The controller supplies the exact user-selected object and scope; supply no arguments.',
                        'input_schema': {'type':'object','properties':{},'additionalProperties':False}}
                       if tool['id'] == chosen['tool_id'] else tool for tool in visible]
            for tool in visible:
                if tool['id'] == engine.COMPLETE['id']:
                    tool['input_schema'] = copy.deepcopy(tool['input_schema'])
                    tool['input_schema']['properties'].pop('semantic_conclusion', None)
        proposal = await suggest_tool(prompt_agent, visible, claimed['goal'], context={'untrusted_scratchpad': scratchpad})
        if chosen and proposal.get('tool_id') == chosen['tool_id']:
            if proposal.get('inputs') != {}: raise ValueError('Bound recommendation read accepts no model-supplied arguments')
            proposal['inputs'] = bound_inputs(claimed['context'])
        await verify_sources(claimed, dict(request.headers))
        return proposal
    async def dispatch(tool_id, inputs):
        current_agent, current_tools = await asyncio.to_thread(selected, claimed['agent_id'])
        current_tools = scoped_tools(current_tools, claimed.get('context'))
        if engine.contract(current_agent, current_tools) != claimed['contract_digest']:
            raise HTTPException(403, 'Read goal tool contract changed')
        await asyncio.to_thread(verify_grant, claimed['credential_fingerprints'])
        from .source_revisions import verify as verify_sources
        try:
            await verify_sources(claimed, dict(request.headers))
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if claimed['credential_fingerprints'] != credential_snapshot(claimed['credential_fingerprints'].keys()) or claimed['transport_fingerprint'] != transport_snapshot():
            raise HTTPException(403, 'Read goal authorization changed')
        from backend.eif_platform.operations import OperationContext, operation_scope
        from backend.eif_platform.trace_context import agent_scope
        with agent_scope(claimed['run_id'], claimed.get('on_behalf_of'), datetime.fromisoformat(claimed['deadline_at']).timestamp()), operation_scope(OperationContext(claimed['run_id'], claimed['deadline_at'])):
            result = await routes._dispatch({'agent_id': claimed['agent_id'], 'tool_id': tool_id, 'inputs': inputs}, request)
        return result.get('result', {})
    async with execution_heartbeat(heartbeats, f"{claimed['run_id']}:{claimed['execution_id']}"):
        await engine.drive(claimed, propose=propose, dispatch=dispatch, save=save, tools=tools)


_cursors = {}


async def candidates(limit):
    """Bounded rotating pages, so an old running goal cannot starve new goals."""
    result = []
    for state in ('queued', 'interrupted', 'running'):
        rows = await asyncio.to_thread(store.find_by_field, 'status', state, limit=limit, after_key=_cursors.get(state, ''))
        if not rows:
            rows = await asyncio.to_thread(store.find_by_field, 'status', state, limit=limit)
        if rows:
            _cursors[state] = rows[-1]['run_id']
        result.extend(rows)
    return result[:limit]
