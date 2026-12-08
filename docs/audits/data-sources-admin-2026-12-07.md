# Admin data sources review — 2026-12-07

## Scope

Admin → Data sources UI and the backend routes behind it:

- `frontend/src/Components/RestSourcesPanel.js` (REST data sources, field inventory below)
- `frontend/src/Components/ConnectorSourcesPanel.js` (enterprise connectors)
- `frontend/src/Components/OslcSourcesPanel.js` (linked lifecycle snapshots)
- `backend/data_pipeline_service/rest_router.py`, `connector_router.py`, `speed_router.py`
- `backend/oslc_service/router.py` (snapshot pull and read)

## Method and evidence

- Static review of the code above. No live browser click-through was done: the Data Pipeline service on port 8019 was not reachable from the review shell, and no Admin API key was available, so the "Required API key is missing" state in the reported screenshot was not reproduced live.
- Repository state: not a git repository at review time, so no revision or dirty-tree status is recorded.
- Commands run:
  - `frontend`: `npx vitest run src/Components/RestSourcesPanel.test.js src/Components/RestSourcesAudit.test.js` — 2 files, **27 passed**, exit 0. Node v26.13.0.
  - `backend`: `backend\.dt_venv\Scripts\python.exe -m pytest` over `test_rest_sources.py`, `test_rest_submissions.py`, `test_connector_sources.py`, `test_connector_semantics.py`, `test_oslc_sync.py`, `test_oslc_services.py`, `test_source_profiles.py`, `test_source_identity_fidelity.py`, `test_semantic_source_availability.py`, `test_rest_source_timing_audit.py`, `test_admin_postgres_datasource.py`, `test_speed_event_openapi.py`, `test_windchill_setup_source.py` — **164 passed**, exit 0.
- Mocked/live boundary: all tests use mocked HTTP and isolated stores. Nothing contacted a live PLM, connector, OSLC provider, PostgreSQL or the running services.
- Not run: browser testing of each field and button, live Admin key flow, OSLC live pull, PowerShell service checks.

## REST panel field inventory (static)

| Control | Constraint in code | Notes |
| --- | --- | --- |
| Source ID | required, 3–63 chars, `[a-z](?:[a-z0-9]|-){2,62}`, prefilled `rest-…` | Inside a collapsed "Additional settings" block. Prefilled, so the browser's hidden-required block only applies if a user clears it. |
| Source name | required, max 500 | |
| HTTP(S) endpoint | required, `type=url`, max 500 | Server enforces the host and scheme rules. |
| Authentication header | `Authorization` (shown as "Bearer token"), `X-API-Key`, `api-key` | |
| Server secret reference | optional unless the OpenAPI operation requires it; pattern `EIF_REST_SECRET_[A-Z0-9_]{1,64}`, max 81 | Reference only; the secret value is never entered in the UI. |
| Records path | optional, dotted-name pattern | |
| Target model | optional, max 500 | Reference only, not an automatic mapping. |
| OpenAPI JSON import | max 5 MiB; GET operations only | |
| Find registered APIs | client-side filter on name, ID, endpoint | |
| Approved acquisition job | lists only approved, enabled `rest-source-ingest` jobs | |
| Test connection and preview | requires a selected source and `DATA_JOB_EXECUTION_TOKEN` | Shown as a disabled duplicate when no source is selected. |
| Fetch records with worker | requires source, approved job, and no retained pending submission | Disabled without an on-screen reason. |

## Findings

No blocking defect was found. Tests pass for the covered paths. The items below are UX and clarity issues found in the static review.

1. **Raw error text, duplicated.** When both the source and job loads fail, the banner joins two raw backend messages (for example "Required API key is missing Request ID: …") into one line. The text is not actionable and shows request IDs. *Severity: medium (UX).*
2. **No action on the missing-key state.** The load errors do not link to Admin → API access, although the panel's own token check ("Connect the required … in Admin API access") does. *Severity: medium (UX).*
3. **Disabled controls without a reason.** "Fetch records with worker" and the registration button are disabled without a visible explanation. *Severity: low.*
4. **Duplicate disabled button.** "Test connection and preview" appears in the disabled state while no source is selected, in addition to the enabled one. *Severity: low.*
5. **Brittle grant detection in the OSLC panel.** It detects a missing grant by matching a substring of the backend's `detail` text ("No lifecycle resource grant"). A backend wording change silently changes the UI state. *Severity: low (maintainability).*

## Backend observations (no defect found)

- REST registration, preview and submission status use `service_write_identity` with the approval or execution token; reads use `graph_read_identity`. Consistent with the other pipeline routes.
- Connector registration and submission status follow the same pattern.
- OSLC snapshot pull (`POST /remote/sync/{resource_type}`) requires `AGENTIC_APPROVAL_TOKEN`. The Admin panel does not call this route; it only lists and reads snapshots, which need graph read. This is intended.
- The PLM event route's OpenAPI security declaration was fixed earlier today (see `backend/tests/test_speed_event_openapi.py`).

## Not verified

- Visual layout and each field in a real browser.
- The reported live flow: missing Admin key, the Windchill source owner, and whether `windchill-prod` appears in the Admin list.

## Fix status

- Findings 1 and 2 fixed in `RestSourcesPanel.js`: `distinctErrors` shows each distinct load message once (first request ID kept); the access link opens Admin → API access.
- Access helpers moved to `frontend/src/utils/apiAccess.js` (`accessProblem`, `openApiAccess`) and now also used by `ConnectorSourcesPanel.js` and `OslcSourcesPanel.js`.
- Finding 3 fixed: "Fetch records with worker" shows the reason it is unavailable (retained submission, no API selected, host setup, no job). The registration form shows why it cannot be submitted (GET operation not selected or import issue).
- Finding 4 fixed: the duplicate disabled "Test connection and preview" button is replaced by a hint when no API is selected.
- Tests: `RestSourcesErrors.test.js` (3), `RestSourcesPanel.test.js`, `RestSourcesAudit.test.js`, `ConnectorSourcesPanel.test.js`, `OslcSourcesPanel.test.js`: 62 passed, exit 0. Three assertions in `RestSourcesPanel.test.js` and one in `RestSourcesAudit.test.js` were updated because they expected the removed disabled button.
- New `RestSourcesBlockers.test.js` (5 tests) covers the fetch reasons, host-setup reason, and the access link on credential failures and its absence on other failures. With the other source-panel tests: 67 passed, exit 0.
- Not directly tested: the access links in the connector and OSLC panels. No browser check was done; the Data Pipeline service on 8019 is not reachable from this environment.

## Next steps

1. Add tests for the connector and OSLC access links.
2. Run a browser pass of each field and button after the Data Pipeline service is restarted with an Admin key.
