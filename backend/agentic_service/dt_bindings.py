"""Explicit DT role bindings; no runtime imports or implicit tool privileges."""
from copy import deepcopy

ROLE_TOOLS = {
    "intake": ["engineering.inspect", "ontology.register", "pipeline.definitions"],
    "domain_identifier": ["ceim.contract", "context.search"],
    "structure_review": ["pipeline.definitions", "pipeline.run", "pipeline.run.evidence"],
    "semantic_bridge_planner": ["ceim.contract", "ceim.normalize.batch"],
    "entity_conflict_review": ["ontology.merge.preview", "pipeline.run.evidence"],
    "property_conflict_review": ["pipeline.definitions", "pipeline.run", "pipeline.run.evidence"],
    "context_graph_conflict_review": ["context.where_used", "graph.neighborhood", "pipeline.run.evidence"],
    "data_product_interaction": ["data.catalog.products", "data.catalog.product", "data.product.evidence", "pipeline.definitions", "pipeline.run", "pipeline.run.evidence"],
    "kg_interaction": ["graph.analytics", "graph.neighborhood", "oslc.graph_rag"],
    "export": ["ontology.export"],
    "self_learning_review": ["pipeline.run.evidence", "learning.lessons"],
    "orchestrator": ["pipeline.definitions", "pipeline.runs", "pipeline.run.evidence", "data.catalog.products"],
}

PLM_RCA_TOOLS = {
    'ceim.decision.validate': ('ceim', 'POST', '/ceim/decisions/validate'),
    'ontology.decision.entailment': ('ontology', 'POST', '/ontologies/decisions/entailment'),
    'oslc.qm.resolve': ('oslc', 'GET', '/oslc/resources/{element_id}'),
}

TOOLS = [
    ("pipeline.reconciliation.evidence","data_pipeline","GET","/pipeline/speed/reconciliations/{reconciliation_id}"),
    ("learning.lessons", "agentic", "GET", "/learning/lessons"),
    ("pipeline.definitions", "data_pipeline", "GET", "/pipeline/jobs/definitions"),
    ("pipeline.runs", "data_pipeline", "GET", "/pipeline/jobs/runs"),
    ("pipeline.run.evidence", "data_pipeline", "GET", "/pipeline/jobs/runs/{run_id}"),
    ("pipeline.run", "data_pipeline", "POST", "/pipeline/jobs/definitions/{job_id}/{version}/run"),
    ("data.catalog.product", "catalog", "GET", "/catalog/products/{product_id}"),
    ("data.product.evidence", "data_products", "GET", "/data-products/evidence/{product_id}/{version}"),
]

# Read-only Analytics/ODS business-mart evidence for KPI decision support.
# Every route is a READ ONLY, statement-timed query behind graph read identity.
KPI_TOOLS = [
    ("analytics.datasets", "data_pipeline", "GET", "/pipeline/semantic/datasets"),
    ("analytics.models", "data_pipeline", "GET", "/pipeline/semantic/models"),
    ("analytics.marts", "data_pipeline", "GET", "/pipeline/semantic/marts"),
    ("analytics.mart", "data_pipeline", "GET", "/pipeline/semantic/marts/{mart_id}"),
    ("analytics.mart.rows", "data_pipeline", "GET", "/pipeline/semantic/marts/{mart_id}/rows"),
    ("analytics.mart.report", "data_pipeline", "GET", "/pipeline/semantic/marts/{mart_id}/report"),
    ("analytics.dataset.values", "data_pipeline", "GET", "/pipeline/semantic/datasets/{dataset_id}/values"),
    ("analytics.history.values", "data_pipeline", "GET", "/pipeline/semantic/history/values"),
    ("analytics.history.entity", "data_pipeline", "GET", "/pipeline/semantic/history/entity"),
]

# Live Windchill reads for questions about parts and BOMs. Nothing is stored or written.
WINDCHILL_TOOLS = [
    ('windchill.parts', '/change-intelligence/windchill/parts',
     'Find parts in Windchill, read live, by part number or name words. Always use this when the request says Windchill.'),
    ('windchill.bom', '/change-intelligence/windchill/parts/{number}/bom',
     'Show the bill of materials (BOM) of one part: every component below it with quantities, read live from Windchill. '
     'Use for BOM, structure or component questions that name a part number.'),
]

KPI_DECISION_PROMPT = (
    'Your role is kpi-decision-assistant. Answer KPI and option-comparison questions only from approved '
    'business-mart evidence. List marts with analytics.marts. For KPIs, history and breakdowns read analytics.mart.report. Otherwise confirm the mart receipt and that its analytics '
    'model status is approved, then read eif_analytics_fact_kpi and the per-entity measures with analytics.mart.rows: '
    'eif_analytics_profile_measure and eif_analytics_profile_dim for profile marts (each dimension carries its '
    'ontology class and OSLC resource type), or eif_analytics_fact_measure for legacy PLM marts, plus '
    'eif_analytics_ods_value. For how many records held a value on a date, or how long records stay in each value, read '
    'analytics.history.values with the class_iri and property_iri a profile tracks (and at for a date); for one record\'s '
    'value changes read analytics.history.entity with its entity_iri. Compare options per entity, not only aggregates. Quote recorded values with their units, mart_id and '
    'model name/version; never compute, estimate or invent a KPI value or formula. For each option state which '
    'recorded constraints it meets or fails; use ceim.decision.validate and ontology.decision.entailment where a '
    'decision record is selected. If a value, unit or approval is missing, say the comparison is incomplete. '
    'Your output is advisory: it does not approve, publish or authorize an engineering change.')

COMPANION_PROMPT = (
    'Your role is knowledge-companion. Answer conversational questions from retrieved business context, graph, '
    'document and OSLC evidence with citations. Route KPI values and option comparisons to kpi-decision-assistant '
    'evidence rather than restating numbers from graph properties. Report unanswerable questions as such.')

WINDCHILL_PROMPT = (
    'Your role is windchill-parts. Look up parts and bills of materials live in Windchill. Use windchill.bom when the '
    'request asks for a BOM, structure, components or contents of a part number; set view only when the request names one, '
    'such as Design or Manufacturing. Use windchill.parts to find parts by number or name, passing only the search words. '
    'These are current Windchill records, not approved EIF evidence; never invent a part number.')

# Agents that must be visible in Agentic Control alongside the catalog and DT roles.
DECISION_AGENTS = [
    # Two tools only: a small model chooses reliably here, and not among the larger agents' many searches.
    dict(id='windchill-parts', name='Windchill Parts and BOM', approval_required=False,
         description='Finds parts and shows bills of materials, read live from Windchill.',
         tools=[tool[0] for tool in WINDCHILL_TOOLS], system_prompt=WINDCHILL_PROMPT),
    dict(id='kpi-decision-assistant', name='KPI Decision Assistant', approval_required=False,
         tools=[tool[0] for tool in KPI_TOOLS] + ['ceim.decision.validate', 'ontology.decision.entailment',
                                                  'graph.business_context'],
         system_prompt=KPI_DECISION_PROMPT),
    dict(id='knowledge-companion', name='Knowledge Companion', approval_required=False,
         tools=['graph.search', 'windchill.parts', 'windchill.bom', 'context.search', 'graph.business_context', 'graph.business_answer', 'graph.document_evidence',
                'oslc.graph_rag', 'analytics.marts', 'analytics.mart.rows', 'analytics.mart.report', 'analytics.history.entity'],
         system_prompt=COMPANION_PROMPT),
]


def extend_catalog(source):
    catalog = deepcopy(source)
    for agent in catalog['agents']:
        if agent['id'] in {'ontology-governor','ontology-steward'} and 'learning.lessons' not in agent['tools']:
            agent['tools'].append('learning.lessons')
    for agent in catalog['agents']:
        if agent['id'] in {'graph-analyst','ontology-steward'}:
            if 'pipeline.reconciliation.evidence' not in agent['tools']:agent['tools'].append('pipeline.reconciliation.evidence')
            if agent['id']=='graph-analyst' and 'pipeline.run.evidence' not in agent['tools']:agent['tools'].append('pipeline.run.evidence')
            if 'pipeline.reconciliation.evidence' not in agent['system_prompt']:agent['system_prompt'] += ' For a selected reconciliation_id, inspect pipeline.reconciliation.evidence. Explain its retained semantic checks and recovery state; do not equate reconciliation with business correctness or publication approval. Memory is advisory; current owning-service evidence wins.'
            if agent['id']=='graph-analyst' and 'For a selected run_id inspect pipeline.run.evidence' not in agent['system_prompt']:
                agent['system_prompt']+=' For a selected run_id inspect pipeline.run.evidence before explaining ingestion or mapping readiness. Do not invent source columns or semantic mappings from run metadata.'
    existing = {tool["id"] for tool in catalog["tools"]}
    for identifier, service, method, path in TOOLS:
        if identifier not in existing:
            catalog["tools"].append(dict(id=identifier, service=service, method=method,
                                         path=path, transport="openapi", mutates=method != "GET"))
    for identifier, (service, method, path) in PLM_RCA_TOOLS.items():
        if identifier not in existing:
            catalog['tools'].append(dict(id=identifier, service=service, method=method, path=path,
                                         transport='openapi', mutates=False))
    for identifier, service, method, path in KPI_TOOLS:
        if identifier not in existing:
            catalog['tools'].append(dict(id=identifier, service=service, method=method, path=path,
                                         transport='openapi', mutates=False))
    for identifier, path, description in WINDCHILL_TOOLS:
        if identifier not in existing:
            catalog['tools'].append(dict(id=identifier, description=description, service='agentic', method='GET', path=path,
                                         transport='openapi', mutates=False))
    ids = {agent["id"] for agent in catalog["agents"]}
    for role, tools in ROLE_TOOLS.items():
        identifier = "dt-" + role.replace("_", "-")
        if identifier not in ids:
            catalog["agents"].append(dict(id=identifier, name="DT " + role,
                                         tools=tools, approval_required=False))
    for agent in DECISION_AGENTS:
        if agent['id'] not in ids:
            catalog['agents'].append(deepcopy(agent))
    from .prompt_policy import attach_policies
    return attach_policies(catalog)


def capabilities():
    return {"roles": ROLE_TOOLS, "execution": "/api/v1/runs",
            "agent_id_format": "dt-<role with underscores replaced by hyphens>",
            "analytics": {"job_type": "schema-analytics-product", "quality_profile": "schema-analytics-v1",
                          "requires": "approved enabled job definition and immutable input"},
            "unsupported": ["automatic lesson promotion", "automatic publication approval"],
            "governed_learning": {"status":"/api/v1/learning/status", "scope":"receipted mapping review hints", "model_training":False},
            "external_client_binding_required": True}
