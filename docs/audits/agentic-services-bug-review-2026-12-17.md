# Agentic services bug review (2026-12-17)

**Scope:** the agentic service (`backend/agentic_service`, port 8012), the Windchill poller and orchestrator (`backend/windchill_mcp`), and the agent registry (32 agents, 84 tools, 6 workflows).

**Method:**
- Read the live service logs (`logs/windows-services/agentic.*`, `windchill-poller.err.log`).
- Ran the agentic and Windchill tests (101 files: 1035 passed, 9 skipped).
- Scanned the code for blocking calls inside async functions, mutable defaults, unescaped Windchill query values and invalid string escapes.
- Read the error paths of the change-intelligence routes.

## Findings

| # | Severity | Where | Bug | Evidence |
|---|---|---|---|---|
| B1 | Medium | `change_intelligence_routes.py` `run_summary_report`; `summary_agent.collect` | When Windchill is unreachable, the learning agent's summary report returns an unhandled **HTTP 500**. The RCA and solution routes return **503** "Windchill is not reachable" in the same case. `summary_agent.collect` calls Windchill without turning `WindchillMCPError` into `rca_evidence.SourceUnavailable`, and the route catches only `LookupError`. | `POST /summary/CAPA/0000010029` returned 500 at 22:51 with traceback `summary_agent.py:133 → event_sync.read_all → WindchillMCPError`. The same call returned 200 before and after. |
| B2 | Fixed 2026-12-18 | `summary_agent` (learning agent) | The CR 10026 summary report is still rejected ("Give at least three sections"): the model returns fewer sections than the report requires, so no lesson is kept for that change. CAPA 0000010029 works since `9d52525`. | Recorded during the learning fix earlier today; not changed since. |
| B3 | Low | `solution_agent._parts` (line 67) | Part numbers read from Windchill are put into an OData filter as they are. Elsewhere, `contract._number` checks numbers before they are used. A part number containing `'` breaks the query, and could change the filter. | The where-used walk passes parent numbers from Windchill straight into the next query. `rca_evidence.py:183` turned out safe: its parts come from `affected()`, which already checks `contract.NUMBER`. |
| B4 | Low (noise) | `router.py` lines 537 and 1066 | A client that disconnects (`CancelledError`) is logged at ERROR as "Companion request failed", so normal cancellations look like failures in the log. | `10:27:53 ERROR … Companion request failed: type=CancelledError`. |
| B5 | Low (maintenance) | `change_intelligence_routes.py:1057`, `change_workspace.py:33`, `summary_agent.py:103`, `poller.py:184` | The poller state path default `data/windchill/poller-state.json` is repeated in four places, relative to the working directory. They agree today. A change to one, or a service started from another folder, would make the pages read a different file from the one the poller writes. | Code read. |
| B6 | Cosmetic | `backend/Services/owl_step_engine.py` lines 404 and 765 (not an agentic service) | `"deploy\infra\\…"` has an invalid escape (`\i`). Python warns, and the message prints correctly only by chance. | `SyntaxWarning: invalid escape sequence '\i'` during the tests. |

## Not bugs (checked)

- **Windchill MCP HTTP 500 (poller, and the 503 responses on assessment, solution and recommendation):** the Windchill server behind the Azure gateway is down. The poller retries every cycle and the routes return 503, as designed.
- **`/readyz` 503 at start-up:** these happen while dependencies are still starting, before the service reports ready.
- **Blocking calls inside async code:** none found. No `time.sleep` or `requests.*` inside `async def` in the agentic or Windchill code.
- **Mutable default arguments:** none found.
- **Agent registry:** all 32 agents have valid tools, tags and handoffs. The catalog contract rejects unknown handoffs (tested).

## Fixes applied (2026-12-17)

B1 to B6 are fixed. B2 was fixed on 2026-12-18: a rejected report is asked for again with the missing section names, up to `SUMMARY_LLM_RETRIES` times (default 2). Proof on CR 10026 waits for the Windchill server.

- **B1:** `summary_agent.collect` checks the number with `contract._number` and raises `SourceUnavailable` when the record can't be read. `run_summary_report` returns 503. The poller's learning-agent runner treats 503 as *waiting*, like the RCA and solution runners, so an outage doesn't use up attempts.
- **B3:** `solution_agent._parts` drops numbers that fail `contract.NUMBER` before building the filter.
- **B4:** a client cancellation is logged at INFO ("cancelled by the client"); real failures stay at ERROR.
- **B5:** `windchill_mcp.poller.state_file()` is the one place for the path. A relative path is taken from the repository root. The poller, `summary_agent`, `change_workspace` and the process status route use it.
- **B6:** the escape is corrected.

**Tests:** `backend/tests/test_agentic_bug_fixes_2026_12_17.py` (5 new). The agentic, Windchill and settings tests: 1046 passed, 9 skipped.

## Suggested fixes (as proposed)

- **B1:** in `summary_agent.collect`, wrap the Windchill reads the way `rca_evidence.collect` does, raising `SourceUnavailable`. In `run_summary_report`, map that to 503 "Windchill is not reachable; try again later." Add a test where the reader raises `WindchillMCPError`.
- **B2:** when the model returns fewer than three sections, ask once more with the missing section names, or accept a two-section report marked "incomplete" for the reviewer. To decide with the report owner.
- **B3:** pass the part numbers through `contract._number`, and skip and log a number that fails the check, as the contract module does.
- **B4:** log `asyncio.CancelledError` at INFO ("client closed the request") and re-raise it.
- **B5:** one `poller_state_path()` helper in `windchill_mcp`, with the default resolved against the repository root, used by all four places.
- **B6:** use a raw string or `\\i`.
