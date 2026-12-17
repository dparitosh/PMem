# Service and API catalog

Deployment inventory: [services.json](../../deploy/infra/deployment/services.json).
Each HTTP service exposes `/openapi.json`, `/docs`, `/healthz`, `/readyz`, and
`/odata/$metadata`. OpenAPI is the authoritative operation-level contract;
OData advertises capabilities, not a complete OData entity implementation.

| Service | Port | Python package | API families | Responsibility |
|---|---|---|---|---|
| Schema sets | 8010 | backend.qif | /api/v1/qif | Multi-file engineering schema processing; QIF compatibility namespace |
| Ontology | 8011 | backend.ontology_service | /api/v1/ontologies, /api/v1/modeling, /api/v1/metadata-registry, /api/v1/admin | Semantic artifacts, review lifecycle, modeling and registry |
| Agentic | 8012 | backend.agentic_service | /api/v1/agents, /api/v1/tools, /api/v1/workflows, /api/v1/chat | Tools, orchestration and graph evidence retrieval |
| Graph | 8013 | backend.graph_service | /api/v1/graph, /api/v1/graphql, /api/v1/sparql | Graph publication and query surfaces |
| Ingestion | 8014 | backend.ingestion_service | /api/v1/ingestion, /api/v1/import, /api/v1/source-profiles, /api/v1/schema-conversions | Source capture, parsing and profile normalization |
| OSLC | 8015 | backend.oslc_service | /api/v1/oslc | Engineering resource interfaces and remote providers |
| Catalog | 8016 | backend.data_catalog_service | /api/v1/catalog | Product discovery and artifact retention |
| Data products | 8017 | backend.data_product_service | /api/v1/data-products | Product manifests, packaging and catalog outbox |
| CEIM | 8018 | backend.ceim_service | /api/v1/ceim | Canonical mapping, validation and approved publication requests |
| Data pipeline | 8019 | backend.data_pipeline_service | /api/v1/pipeline | Job definitions, runs, quality evidence and event reconciliation |

The deployment also runs two portless workers: `backend.data_product_service.worker`
for the durable catalog outbox and `backend.data_pipeline_service.worker` for
PostgreSQL-leased data jobs. Spark/JVM work runs only in the latter when
`EIF_PIPELINE_EXECUTION_MODE=worker`.
The React/Vite frontend is in `frontend`, with service routing in
`frontend/src/config.js`. It normally listens on 3000 during development.

The agentic service also serves `/api/v1/change-intelligence/investigations/{id}` (read, with the escape-point
proposal and any confirmation) and `POST .../investigations/{id}/escape-point/confirmation` (quality reviewer,
personal approval key, role `rca_reviewer`; confirmations stored in PostgreSQL namespace
`change_investigation_escape_points`). Root cause analysis for Windchill NC, problem report and CAPA records is served under `/api/v1/change-intelligence/rca/...`
(Windchill read only; analyses in PostgreSQL namespace `windchill_rca_analyses`; confirmation by `rca_reviewer`); CAPA solution options under `/api/v1/change-intelligence/solution/CAPA/...`
(namespace `windchill_capa_solutions`); live Windchill part and BOM reads (nothing stored) under `/api/v1/change-intelligence/windchill/parts...`;
summary reports under `/api/v1/change-intelligence/summary/...`
(namespaces `windchill_summary_reports`, `windchill_lessons`).
The Windchill poller (`backend.windchill_mcp.poller`) is a portless worker; with `WINDCHILL_ATTRIBUTE_WRITE_ENABLED=true` it writes agent results to the EIF_* attributes on CAPAs and change requests (`attribute_sync`).
With `WINDCHILL_AUTO_APPROVE=true` (off by default) it also accepts, authorizes and executes each change's event-processing request with `DATA_JOB_EXECUTION_TOKEN` (status read with `GRAPH_READ_TOKEN`, Change Control at `EIF_OSLC_BASE`), so the whole Windchill-to-decision flow runs unattended. EIF refuses it while a project approval directory (named approvers) is configured.

## Compatibility ownership

`GET /api/v1/ontologies/stack` (graph read) returns every registered ontology placed in one of four layers (industry foundation, application, standards and source systems, business and decision), with one current version per family and older versions as history. The layers come from `backend/ontology_service/resources/ontology-stack.json`.

The `/api/v1/ontology` namespace is split during migration: upload, registered
artifacts, taxonomy, reasoning, inference preview and export belong to ingestion;
semantic rules, mappings and domain workbench operations belong to ontology.
Do not route this whole namespace to one service.

## Catalogs and truth sources

- Deployment addresses/modules: `deploy/infra/deployment/services.json`.
- Callable agent tools: `backend/agentic_service/catalog.json` (a selected tool
  allowlist, not an inventory of every API).
- Full API contract: each service's generated OpenAPI.
- Operational data products: PostgreSQL catalog records.
- Pending acceptance and limitations: `docs/ACCELERATED_DELIVERY_TRACKER.md`.

These describe implemented boundaries, not production certification. Entra
service identity, publication integration and full acceptance remain subject to
the delivery tracker.

**Ollama (offline model).** Agent goals use the platform model (`USE_LLM`); `COMPANION_LLM_PROVIDER` changes only Companion answers. Every Ollama request sends the same `num_ctx` (`OLLAMA_NUM_CTX`, default 8192, llama3's limit), so long prompts are not silently cut and the model is not reloaded between calls; `OLLAMA_KEEP_ALIVE` keeps the model loaded between requests.
