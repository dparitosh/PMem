# Customer deployment audit - 2026-12-08

Scope: the EIF platform on Windows for a fresh customer install, with the Windchill MCP to EIF PLM event path, the Admin data-source UI, and the agentic orchestration fixes made since 2026-12-07.

## Revision and tree state

- Branch: `EIF` (remote `github` = `dparitosh/PMem`). The GitHub default branch was not changed.
- Commits covered by this audit: `be81580`, `b0ce297`, `76bbe84`, `fbf8544`, `3e4b4e0`, `4d51d31`.
- Working tree at audit time: clean (`git status --short` empty) before this document was added.
- Nothing has been pushed by this audit. Push to `github` on `EIF` only on request.

## What was run

| Check | Command or source | Result | Evidence |
|---|---|---|---|
| Full backend suite, final code | `backend/.dt_venv/Scripts/python.exe -m pytest backend/tests -q -p no:cacheprovider` run from the `PMem` folder | 3980 passed, 37 skipped, 115 warnings, exit 0 (7m30s) | scratchpad `backend-final.txt` |
| Frontend suite | `npx vitest run` in `frontend` (earlier in the session, final code) | 196 files, 1299 tests passed, exit 0 | session log |
| Targeted OpenAPI and pipeline | pytest on the OpenAPI contract and speed/event tests | 49 passed | session log |
| Windchill suites | poller, internal HTTP, hardening, setup source | 89 passed | session log |
| Admin source-panel UI | vitest on RestSources, ConnectorSources, OSLC panels | 67 passed | session log |
| Orchestration guards | pytest on guard tests with related modules | 102 passed | session log |
| Fresh install | `deploy/Setup-EIF.cmd -Action Setup` on a new database | completed | `logs/installation/runs/setup-Setup-20261208-093613-01a21d0f.log` |
| Service readiness | services on ports 8110-8119 and frontend on 3100 | answered readiness checks after install | session log |

Mocked versus live:
- Windchill MCP calls in tests use fake transports and a fixed DNS resolver table. No live Windchill call was made because `WINDCHILL_MCP_URL` is not set.
- Ollama was not reachable through the APIM route during the session (404), so no live LLM call was verified.
- No live browser pass was made on the Admin Data sources page, because it needs the Admin API key supplied by the user.

## What was not run

- Target-server release gates in `deploy/infra/deployment/CUSTOMER_RELEASE.md`. These require the customer target server and were not run here.
- Live Swagger "Authorize" check on the event endpoint after restarting the Data Pipeline service.
- Live Windchill event path. The user must supply the internal host, port and path.
- Router dispatch, goal runner and MCP transport were not reviewed line by line in this pass.
- Reconcile `executor_stopped` trust was not reviewed.

## Findings

### Fixed in this cycle

1. **Windchill source listing returned 403.** Listing used the approval token. Fixed with a separate read token (`GRAPH_READ_TOKEN`) in `backend/windchill_mcp/setup_source.py`.
2. **Swagger had no bearer field for the PLM event endpoint.** Fixed with explicit `openapi_extra` security on the route; `describe_security` now preserves it and no longer adds an empty alternative (`backend/eif_platform/openapi_contract.py`, `backend/data_pipeline_service/speed_router.py`). Covered by `backend/tests/test_speed_event_openapi.py`.
3. **Orchestration KeyError risks.** Term-index entries without an IRI, missing term index, and selecting a correction without a signed RCA now fail safely (`ontology_orchestrator.py`, `goal_routes.py`). Covered by `backend/tests/test_orchestration_keyerror_guards.py`.
4. **Admin data-source UX.** Duplicate error banners, missing access links, disabled buttons without reasons and a duplicate disabled button were fixed in the REST, connector and OSLC panels (`frontend/src/utils/apiAccess.js`, `RestSourcesPanel.js`). See [data-sources-admin-2026-12-07.md](data-sources-admin-2026-12-07.md).
5. **Windchill poller transport.** Plain HTTP is allowed only for private addresses, or for hosts that resolve only to private addresses, and only when `ALLOW_INSECURE_INTERNAL_HTTP` is exactly `true`. Named public hosts, public IPs and unresolvable names are refused. The service credential is read from the environment (`WINDCHILL_MCP_SERVICE_TOKEN`); the APIM key is optional. Covered by `backend/tests/test_windchill_internal_http.py`. Commits `76bbe84`, `fbf8544`.
6. **Hard-coded local paths and tooling leftovers.** `docs/audits/prompt-audit-2026-10-28/discover.py` now uses repository-relative paths. `.claude/` and `data/ontology_service*/` are gitignored (`be81580`, `4d51d31`).

### Open, must resolve before customer delivery

7. **Seven token values remain in the local `.env.local`.** They were pasted in chat during the session and must be treated as exposed. Rotate them and remove them from the file before packaging. The user chose "Not now" for this; it is still open. `.env.local` is gitignored and excluded from packaging.
8. **OpenAPI docs are enabled by default.** `backend/main.py` sets `docs_url="/docs"`, `redoc_url="/redoc"` and `openapi_url="/openapi.json"` unconditionally. Decide whether production disables them or restricts them to the authenticated gateway.
9. **Internal HTTP for Windchill requires customer security approval.** The flag is a deliberate exception. The customer must approve it, or the Windchill host must be reached over HTTPS.
10. **Windchill URL, hostname and service token are not configured.** The customer team must supply the internal host, port and path, and the service credential must be placed in the environment, not in `.env.local`.
11. **Leftover database and archive.** The empty `eif_fresh` database and the `depo_legacy_archive_20261208` archive exist on the development PostgreSQL server. Decide whether to drop them; this audit did not drop anything.
12. **Leftover archive folder.** `data/ontology_service_legacy_archive_20261208` holds nine ontology metadata files from the earlier install. It is ignored by git and should not ship.

### Checks that passed

- No real-looking secret values are tracked in git; only `.example` files carry placeholders.
- Packaging excludes `.env` and `.env.local`.
- Python dependencies are pinned: 190 locked distributions with SHA-256 hashes, installed with `--require-hashes` in `install-eif.ps1` and `install-eif-service.ps1`.
- Default `AUTH_MODE` is `token`. `disabled` is allowed only on loopback with `EIF_ALLOW_INSECURE_LOCAL_AUTH=true`.
- Default bind is 127.0.0.1.
- Production profile validation exists in `test-eif-deployment.ps1 -Profile Production`; it was not run against the customer target.
- Installer decides between new and existing install from `eif_schema_migrations`, `eif_registry`, or ontology metadata. A fresh database and empty ontology folder took the new-install path.

### Process notes

- A background elevated PowerShell task (`bo285qq0a`) was started earlier to change ownership of `C:\Users\Admin\AppData\Local\Temp\pytest-of-Admin`. It is outside the audited code and is not part of the release. Its result was not reviewed in this pass.
- The Bash tool was denied by the auto-mode classifier during the installer run; that denial was not worked around.

## Decision

The code path for the Windchill event flow and the Admin UI is covered by automated tests on the committed revision. The platform is **not yet ready for customer delivery**. Items 7 to 10 are blocking. Item 11 and 12 are cleanup. Target-server release gates in `CUSTOMER_RELEASE.md` must pass on the customer server before delivery.
