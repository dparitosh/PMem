# Agentic investigation stability review, 2026-12-07

## Scope

- Engineering investigation: `backend/engineering_investigation/` (routes, store, draft schema)
- Change investigation agent: `backend/agentic_service/change_investigation.py`, `bounded_llm.py`
- Frontend: `frontend/src/features/engineering-investigation/` and `frontend/src/features/recommendations/`

## Revision and tree

- Branch `EIF`, HEAD `4ba358c`. Working tree is dirty (Windchill integration files, audit records, `retired-files.json`). The investigation code is committed at `6ada827`.

## Commands and results

```
backend\.dt_venv\Scripts\python.exe -m pytest backend/tests/test_change_investigation.py backend/tests/test_engineering_investigation.py backend/tests/test_change_identity.py backend/tests/test_recommendation_business_names.py backend/tests/test_recommendation_object_resolution.py backend/tests/test_requirement_business_answers.py backend/tests/test_semantic_workflow_service.py backend/tests/test_graph_existing_search.py -q
```
Result: 86 passed.

```
backend\.dt_venv\Scripts\python.exe -m pytest <15 change-intelligence, control-plane, recommendation, guardrail, approval and agent-UX test files> -q
```
Result: 203 passed, 1 warning (rdflib deprecation).

```
cd frontend; npx vitest run src/features/engineering-investigation src/pages/ChangeImpactPage.test.js src/Components/RecommendationsTab.test.js src/features/recommendations
```
Result: 10 files, 85 tests passed.

## Mocked or live

Every run above is mocked or local. No live language model was called. No Windchill or APIM call was made.

## Not run

- Live LLM recommendation (the fallback when the model is unavailable is covered by the route code, not by a live run).
- Multi-process load on the JSON store.
- Full backend and frontend suites.

## Findings

| # | Severity | Finding | Location | Status |
|---|---|---|---|---|
| 1 | High | Fixed: confirm, save and decision now run as one locked read-check-write (`store.modify`); test `test_save_after_confirm_is_refused_and_leaves_the_draft_unchanged`. Original finding: race: a draft can be saved after its analysis is confirmed. `save_draft` checks the status, then writes without a lock, so a concurrent `confirm` can land in between. The calculated result would then not match the saved draft. From code reading; not reproduced. | `routes.py` `save_draft`, `confirm` | Fixed |
| 2 | Medium | Fixed: the decision check and write are one locked section; test `test_only_one_of_concurrent_decisions_is_recorded` (8 concurrent requests, one 200, seven 409). Original finding: two concurrent engineering decisions can both pass the "already recorded" check; the last write wins and the first decision is lost. From code reading. | `routes.py` `record_decision` | Fixed |
| 3 | Medium | Fixed: an exclusive file lock (`<file>.lock`) covers other processes; temporary files are unique. Tests `test_no_lost_updates_between_processes` (4 processes, 100 updates) and `test_no_lost_updates_between_threads`. Original finding: the JSON store uses an in-process lock only. Several worker processes can lose updates, and they share one temporary file name. | `store.py` `_write`, `_exclusive` | Fixed |
| 4 | Medium | Fixed: an unreadable store returns 503 and the file is left unchanged; tests `test_unreadable_store_returns_503_and_is_not_overwritten` and `test_store_with_a_non_object_document_is_reported_not_used`. Original finding: a corrupt `analyses.json` raises `JSONDecodeError` on every read, so every analysis endpoint returns 500 until the file is repaired. | `store.py` `_read` | Fixed |
| 5 | Info | Model failures are handled: the recommendation route falls back to the engine's choice and records the reason. | `routes.py` `recommendation`, `change_investigation.apply_recommendation` | Covered by tests |
| 6 | Info | The recommendation is returned to the caller and not stored. A decision recorded later does not link back to it. | `routes.py` | Design gap |

## Fixes applied

Findings 1 to 4 are fixed. Finding 4 differs from the recommendation below: the store is not moved aside, because that would hide the damage and reset the analyses. The file stays as it is and the endpoints return 503 until someone restores it.

## Recommended fixes (not applied, superseded by the above)

1. Put the status check and the write inside one lock for `save_draft`, `confirm`, and `record_decision` (a compare-and-set in the store).
2. Make the store reject writes whose `expected_version` no longer matches, and use a unique temporary file per write.
3. Use a file lock or a database for the store if more than one process can write.
4. Catch a corrupt store file, move it aside, and report it, rather than failing every request.

## Acceptance still required

- Live recommendation with the configured model, from the customer environment.
- A two-client test of concurrent confirm and save, against the store.
