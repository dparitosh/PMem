# Windchill MCP integration audit, 2026-12-07

## Scope

Code and docs added for the Windchill MCP integration:

- `backend/windchill_mcp/client.py`, `contract.py`, `event_sync.py`, `poller.py`, `setup_source.py`
- `backend/tests/test_windchill_mcp_contract.py`, `test_windchill_event_sync.py`, `test_windchill_poller.py`, `test_windchill_setup_source.py`
- `docs/WINDCHILL_MCP_INTEGRATION.md` (sections 1.2, 2.3, 2.4)
- `deploy/infra/deployment/retired-files.json` (one entry added)

Not in scope: the EIF services that receive the events (data pipeline 8019, agentic 8012, change control 8015), and the frontend.

## Revision and tree

- Branch `EIF`, HEAD `4ba358c`.
- Working tree is dirty. Modified: `deploy/infra/deployment/retired-files.json`, `docs/WINDCHILL_MCP_INTEGRATION.md`, and deleted `docs/audits/prompt-audit-2026-10-28/test_prompt_audit_reproductions.py`. Untracked: the six Windchill source and test files above and `.claude/`.
- None of the Windchill files are committed.

## Commands and results

```
backend\.dt_venv\Scripts\python.exe -m pytest backend/tests/test_windchill_setup_source.py backend/tests/test_windchill_poller.py backend/tests/test_windchill_event_sync.py backend/tests/test_windchill_mcp_contract.py backend/tests/test_retired_release_files.py -q
```

Result: 57 passed, exit 0.

Reproduction (ad hoc, not saved as a test): a Windchill `tools/call` returning `text/html`, and an EIF `202` with a non-JSON body. Both made `submit_changes` raise `JSONDecodeError`. See finding 1.

Earlier in this work: `backend/.dt_venv` Python 3.12, all runs local.

## Mocked or live

- **Mocked:** every test uses `httpx.MockTransport` or fake transports. The tests never reach Windchill, APIM or an EIF service.
- **Live:** none in this audit. Four read-only Windchill calls were made in an earlier session, before the user said not to call from this environment. Their results are not part of this audit.

## Not run

- Live Windchill MCP calls, APIM calls, and the EIF data pipeline (8019) or agentic (8012) services.
- The on-behalf-of token path. It is not built, so the poller refuses to run (exit 2). `test_main_refuses_to_run_without_an_on_behalf_of_provider` covers that refusal.
- The full backend and frontend suites.
- `docs/audits/` link and index checks beyond this entry.

## Findings

| # | Severity | Finding | Location | Status |
|---|---|---|---|---|
| 1 | High | A non-JSON response from Windchill or EIF raises `JSONDecodeError`. `submit_changes` catches only `WindchillMCPError`, `MappingError` and `httpx.HTTPError`, and `run()` catches only `OSError`. One bad response therefore stops the poller process. Reproduced. | `client.py` (`_parse`, `response.json()`), `event_sync.py` (`_post_event`, `response.json()`), `poller.py` (`run`) | Fixed. Non-JSON bodies become `WindchillMCPError` (client) or a `failed` outcome (EIF); `run()` logs the error type and keeps polling. Tests: `backend/tests/test_windchill_resilience.py` (5) |
| 2 | Medium | The response size limit is checked after the whole body is read (`len(call.content)`). Memory use is not bounded by the limit. | `client.py` `call_tool` | Fixed: each POST streams and stops once the limit is passed; tests in `test_windchill_hardening.py` |
| 3 | Medium | `EIF_PLM_DATA_BASE` accepts `http://` for any host. The event token and the APIM key would travel in clear text if set to a non-loopback address. | `poller.py` `Settings.from_env` | Fixed: `WINDCHILL_MCP_URL` and `EIF_PLM_DATA_BASE` must be https, or http to a loopback address; tests in `test_windchill_hardening.py` |
| 4 | Medium | Convention gap: new environment settings belong in `config/deployment.env.example`. None of the `WINDCHILL_MCP_*`, `EIF_PLM_*` or `SPEED_PATH_APPROVAL_TOKEN` variables are there (checked by grep). | `config/deployment.env.example` | Fixed: Windchill and PLM poller settings added with placeholders only. `test_eif_setting_names.py` still passes; it was not checked against this file's contents |
| 5 | Low | A non-UTF-8 change number file raises `UnicodeDecodeError`, which `run()` does not catch. Same cause as finding 1. | `poller.py` `read_change_numbers` | Fixed with finding 1: `run()` catches `ValueError`, which includes `UnicodeDecodeError`; test `test_run_keeps_polling_after_a_number_file_with_invalid_bytes` |
| 6 | Low | `setup_source` calls `listed.json()` without a guard. A malformed listing raises instead of reporting `SetupError`. | `setup_source.py` `register_source` | Fixed: a non-JSON listing is reported as `SetupError`; test in `test_windchill_hardening.py` |
| 7 | Info | The MCP `isError` flag is not raised by `client.py`. `event_sync` now turns it into `MappingError`, so the poller path is covered. Other callers of `call_tool` must check it themselves. | `client.py`, `event_sync.py` | Covered on this path |
| 8 | Info | `occurred_at` is the poll time, so a restart resends accepted changes and EIF answers `conflict`. Documented in §2.4. | `poller.py` | Accepted, documented |
| 9 | Info | Changes returning `rejected` are retried every cycle and logged each time. | `poller.py` | Accepted |
| 10 | Info | Windchill filter injection is blocked: change numbers and OIDs are validated by regex before they reach OData or a path. Covered by contract tests. | `contract.py` | Verified by tests |
| 11 | Info | Tokens do not appear in results or error text (tested). The poller logs only outcome counts, and `setup_source` prints only the source name and the env var name. | `poller.py`, `setup_source.py` | Verified by tests and reading |

## Recommended fixes (not applied)

1. Catch `ValueError` (which includes `JSONDecodeError` and `UnicodeDecodeError`) in `submit_changes` and in `read_change_numbers`, and in `run()` log and continue. Add a test for each reproduction above.
2. Read the MCP response with `client.stream` and stop when the limit is passed, or check `Content-Length` before reading.
3. Require `https://` unless the host is `127.0.0.1` or `localhost`.
4. Add the `WINDCHILL_MCP_*`, `EIF_PLM_*` and `SPEED_PATH_APPROVAL_TOKEN` entries to `config/deployment.env.example`, with placeholders only.
5. Guard `listed.json()` in `setup_source`.

## Acceptance still required

1. Live read of the four Windchill tools from the customer environment, to confirm the field names used by `event_sync` (`ID`, `Number`, `Iteration`, `AffectedObjects[].ID`, and the `{"value": [...]}` wrapper).
2. The on-behalf-of token design and implementation, so the poller can run.
3. Creation and approval of the PLM source with `setup_source`, against a running data pipeline (8019).
4. The outcome write (`record_outcome`), which the server does not yet publish.
