# Python Script Classification

This audit separates API entrypoints from standalone scripts and diagnostics. It is intended for release packaging and customer handoff.

## Summary

- `deploy/infra/deployment/services.json` defines the ten supported FastAPI entrypoints.
- `backend/main.py` is a compatibility host and is not started by the customer deployment.
- root `main.py` is not a server by itself; it re-exports `backend.main.app` for compatibility/tests.
- top-level `deploy/scripts/*.py` are standalone conversion, loading, migration, or cleanup utilities. They are not API endpoints.
- `backend/scripts/*.py` are supported backend fallback CLI tools.
- `deploy/tools/diagnostics/*.py` are supported diagnostics.
- `deploy/tools/import/*.py` are supported import support utilities.
- `deploy/tools/tests/*.py` are developer/test helpers, not APIs.
- `deploy/tools/legacy_root_scripts/` has been removed from the active tree; historical debug scripts should stay out of customer releases.
- Removed root-level backend diagnostics/tests (`debug_excel*.py`, `analyze_splm_structure.py`, `test_ontology_pipeline.py`) from the active API tree.

## API Entrypoints

| File | Type | Status | Notes |
| --- | --- | --- | --- |
| `backend/main.py` | FastAPI app | Compatibility only | Retained while remaining callers migrate; not a supported production Uvicorn target. |
| `deploy/infra/deployment/services.json` | Deployment manifest | Production authority | Defines every supported service module and port. |
| `backend/routes/admin_routes.py` | FastAPI router | Active router | Admin/cleanup API surface. |
| `backend/routes/ontology_routes.py` | FastAPI router | Active router | Ontology/Semantic Bridge API surface. |
| `backend/routes/threedxml_routes.py` | FastAPI router | Active router | 3DXML extraction API surface. |
| `main.py` | Compatibility shim | Import-only | Re-exports `backend.main.app`; not the customer startup target. |

## Supported Standalone CLI / Fallback Scripts

| File | Type | Status | Purpose |
| --- | --- | --- | --- |
| `backend/scripts/import_file.py` | CLI | Supported fallback | Backend-side file import when UI upload/commit is unsuitable for large files or browser timeout recovery. |
| `backend/scripts/run_semantic_workflow.py` | CLI | Supported fallback | Runs semantic workflows such as `instance-link`, ontology validation, dictionary/taxonomy generation, and ontology merge from command line. |
| `deploy/tools/admin/cleanup_neo4j.py` | CLI | Supported admin tool | Destructive cleanup utility; use carefully and prefer Admin UI/API where possible. |
| `deploy/tools/diagnostics/neo4j_diagnostics.py` | CLI | Supported diagnostic | Checks Neo4j/public service health without mutating data. |
| `deploy/tools/diagnostics/ollama_diagnostics.py` | CLI | Supported diagnostic | Checks Ollama-compatible endpoints. |
| `deploy/tools/diagnostics/import_tasks.py` | CLI | Supported diagnostic | Inspects persisted import tasks. |

## Top-Level `deploy/scripts/` Utilities

These are standalone scripts. They are not APIs and are not imported as active FastAPI routes.

| File | Type | Release classification | Notes |
| --- | --- | --- | --- |
| `deploy/scripts/build_3dx_ontology_from_xls.py` | Standalone converter/loader | Utility | Builds 3DXML ontology from XLS source; direct Neo4j usage detected. |
| `deploy/scripts/convert_3dx_schema.py` | Standalone converter | Utility | Converts 3DXML schema assets. |
| `deploy/scripts/convert_xpdmxml.py` | Standalone converter | Utility | Converts XPDMXML assets. |
| `deploy/scripts/load_mbse_xmi_instances.py` | Standalone loader | Utility | Loads MBSE/XMI instances; direct Neo4j usage detected. |
| `deploy/scripts/load_ontology_to_neo4j.py` | Standalone loader | Utility | Loads ontology into Neo4j; direct Neo4j usage detected. |
| `deploy/scripts/load_xpdmxml_instances.py` | Standalone loader | Utility | Loads XPDMXML instances; direct Neo4j usage detected. |
| `deploy/tools/admin/cleanup_neo4j.py` | Standalone cleanup | Admin utility | Maintained explicit maintenance entry point; redundant legacy wrapper removed. |

## Root / Backend-Root Python Files

| File | Type | Release classification | Notes |
| --- | --- | --- | --- |
| `main.py` | Import shim | Keep | Compatibility import for tests/tools. |
| `backend/main.py` | Compatibility app | Keep temporarily | Excluded from the production service manifest. |
| `backend/data_ingestion.py` | Unused router | Removed | Superseded by `backend/ingestion_service`; it had no imports or mounted routes. |
| `backend/chains/cypher_fixed.py`, `backend/chains/cypher_og.py` | Superseded copies | Removed | The active compatibility chain is `backend/chains/cypher.py`. |
| `backend/core/DeveloperApp.py`, `backend/core/CustomAOI_helper.py` | Vendor sample | Removed | Unreferenced sample code depended on absent compiled modules and placeholder credentials. |
| `backend/analyze_splm_structure.py` | Removed diagnostic | Removed | Local SPLM analysis helper was not an API. |
| `backend/debug_excel.py` | Removed diagnostic | Removed | Local Excel debug helper was not an API. |
| `backend/debug_excel2.py` | Removed diagnostic | Removed | Local Excel debug helper was not an API. |
| `backend/test_ontology_pipeline.py` | Removed root-level test | Removed | Root-level test file was not an API entrypoint. |

## `deploy/tools/` Utility Classification

| Area | Type | Release classification | Notes |
| --- | --- | --- | --- |
| `deploy/tools/import/*.py` | Import support utilities | Keep | Upload, poll, commit, parse, and snapshot helpers for support workflows. |
| `deploy/tools/tests/*.py` | Developer/test helpers | Keep out of customer runtime docs | Manual SHACL/API probes; not API entrypoints. |
| `deploy/tools/diagnostics/*.py` | Diagnostics | Keep | Safe customer-support diagnostics when documented. |
| `deploy/tools/admin/*.py` | Admin/destructive tools | Keep with warning | Should require explicit approval and clear docs. |
| `deploy/tools/legacy_root_scripts/` | Removed legacy diagnostics/tests | Removed from active tree | Historical debug scripts are not part of customer workflow. |

## Packaging Recommendation

For customer release, expose these as official surfaces only:

1. `deploy/infra/windows/start-depo-services.ps1` for the supported local service
   startup, invoked with `powershell -NoProfile -ExecutionPolicy Bypass -File`.
2. FastAPI OpenAPI docs from `/docs` and `/openapi.json`.
3. `backend/scripts/import_file.py` for backend import fallback.
4. `backend/scripts/run_semantic_workflow.py` for Semantic Bridge / ontology fallback.
5. `deploy/tools/diagnostics/*` for support diagnostics.
6. `deploy/tools/import/*` for import support workflows.
7. `deploy/tools/admin/cleanup_neo4j.py` only as an admin/destructive tool.

Keep `deploy/tools/tests/*` developer-only. Do not describe top-level `deploy/scripts/*.py` as APIs.
