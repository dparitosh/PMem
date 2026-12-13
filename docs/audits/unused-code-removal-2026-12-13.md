# Unused backend code removal (2026-12-13)

The old single-process host `backend/main.py` and 20 backend files that only it, or nothing, used were removed, with the root `main.py`
shim and nine test files that covered only this code.

**Why it was safe:** no service, worker or script in `deploy/infra/deployment/services.json` reached these files (`main.py` was never
started by the installer), and `deploy/scripts/frontend_api_contract.py` matches all 274 browser calls to the running services.

| Removed | Notes |
| --- | --- |
| `backend/main.py`, `main.py`, `backend/legacy/*`, `backend/eif_platform/legacy_write_guard.py`, `backend/models/schema.py` | Old host and its support files |
| `backend/routes/threedxml_routes.py`, `backend/Services/threedxml_import_service.py` | 3DXML preview served only by the old host; importing 3DXML files is unchanged |
| `manufacturing_process_recommender`, `similar_parts_recommender`, `change_impact_recommender`, `recommendation_semantics`, `recommendation_scope` | Replaced by the shared recommendation engine |
| `ontology_mapping_service`, `ontology_quality_guard`, `ontology_validation_service`, `pipeline_stages_4_7`, `step_0_generate_ontology`, `webhook_validator`, `runtime_state_store`, `core/cypher_safety`, `qif/worker` | Replaced or already retired |

**Kept:** `backend/aoi_gateway` (started separately), `scripts/import_file.py` and `scripts/run_semantic_workflow.py` (run by hand),
`Services/recommendation_compat.py` (listed in the release check; nothing calls it now).

**Upgrades:** the files are listed in `retired-files.json`, so the installer deletes unchanged copies and keeps customised ones.

**Undo:** revert the commit that added this record.

## Checks

| Check | Result |
| --- | --- |
| Backend, full | 4,214 passed, 38 skipped, none failed (4,272 before; the difference is the removed tests) |
| Files reached by services, workers and scripts | 522 before and after |
| Package test | ok: 10 services, 3 workers |
| Live after restart | 10 services connected; Home, Import, Changes, Graph Explorer, Recommendations, Memory insights, Data Products and Admin open without errors |
