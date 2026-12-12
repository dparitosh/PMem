# Agent and orchestration reliability audit, 2026-12-12

Scope: the Windchill poller and orchestrator (`backend/windchill_mcp/`) and the agents it starts (RCA, solution, change impact, change and CAPA summaries in `backend/agentic_service/`). Question asked: why do agent behaviour and orchestration fail in ways that are found only in use?

## Method

1. Listed every exception handler in the poller, orchestrator, Windchill sync and agent modules. Flagged those that neither log, raise nor report a gap.
2. Searched the agent and orchestration code for hard-coded customer values: record numbers, part numbers, users, hosts and workflow states.
3. Built an end-to-end acceptance check, `python -m backend.windchill_mcp.acceptance`. It covers settings, Windchill reads, the trigger states, poller health, the process outcome of each agent, the EIF API, the language model and the lesson store. It is read-only by default. With `--run-agents` it runs each agent once on a record currently in its trigger state.
4. Ran the check live on the EIF installation.

## Root causes

| # | Cause | Effect seen |
| --- | --- | --- |
| R1 | A failed poll cycle wrote nothing to the poller state. | The process view kept showing old results as current. On 2026-12-12 the state was 17 hours old while every Windchill call failed. |
| R2 | Windchill MCP errors were logged by class only, without the HTTP reason. | `WindchillMCPError` gave no hint whether the gateway or Windchill had failed. |
| R3 | Read failures on evidence paths returned empty silently. Affected paths: CAPA escape points, investigation attach, BOM batches, the lesson store. | A change showed "needs evidence", or an incomplete BOM, with no reason anywhere. |
| R4 | Customer workflow facts were fixed in code: agent trigger states, the impact "completed" `EIF_STATUS`, the retry limit. | A Windchill workflow with other state names would start no agent and report no error. |
| R6 | Start and Restart truncated the poller log without archiving it, unlike the EIF services. | The history of the outage before the 07:07 restart was lost. |
| R5 | There was no end-to-end check, only unit tests per module. | Failures across hops were found only in use: CR 10015 retried forever, Open CRs were submitted, a reinstall kept old code, the Companion returned 422. |

## Changes

| Cause | Change |
| --- | --- |
| R1 | The poller records `health` (last success, error, failing since, failed cycles) on every cycle, including failures. `GET /change-intelligence/process/status` returns it as `poller`. |
| R2 | `WindchillMCPError` includes the HTTP status and the first 160 characters of the server's reason. The poller logs it in full; it contains no credentials. |
| R3 | Each of the four paths logs a warning naming what could not be read. Behaviour is unchanged: the decision still holds for evidence, the safe outcome. |
| R4 | New settings, defaults unchanged, all in `config/deployment.env.example`: `WINDCHILL_STATES_RCA`, `WINDCHILL_STATES_SOLUTION`, `WINDCHILL_STATES_IMPACT`, `WINDCHILL_STATES_CHANGE_SUMMARY`, `WINDCHILL_STATES_CAPA_SUMMARY`, `WINDCHILL_EIF_IMPACT_STATUS` and `WINDCHILL_AGENT_MAX_ATTEMPTS`. A state setting with no usable value is refused, not ignored. |
| R6 | Start and Restart copy the previous poller logs to `logs\windows-services\archive\<time>-windchill-poller\`. The poller logs its lifecycle: a start line with its switches, agent states and retries, each failed cycle with the reason, and a "recovered after n failed cycles" line. |
| R5 | The acceptance check (above) prints one PASS/WARN/FAIL row per hop and exits 1 on any FAIL. A trigger state that no Windchill record is in is reported with the states actually seen, which catches a naming mismatch. |

The hard-coding search found no customer record numbers, users or hosts in the agent and orchestration code. Service addresses are defaults that the environment overrides (`EIF_AGENTIC_BASE`, `EIF_OSLC_BASE`, `EIF_PLM_DATA_BASE`, `GRAPH_SERVICE_URL`).

## Live result (2026-12-12)

| Hop | Result |
| --- | --- |
| Windchill MCP | FAIL: HTTP 500 on every call. Windchill server down, confirmed by the user. |
| Poller | Running. Before R1, the outage was visible only in its log. |
| Process outcomes | RCA, solution, impact and CAPA summary: 2 records each, done. Change summary: no records yet. |
| EIF API | PASS |
| Language model | WARN: Ollama health is `generation_unverified` (health does not probe generation). The endpoint is plain `http` to a remote gateway, so the API key travels unencrypted (finding F1). |
| Lessons | 0 parts with approved lessons; 2 summary reports await quality approval. |
| Agents (`--run-agents`) | Not run: Windchill is down. Run again when it is back. |

## Open findings

- **F1:** `OLLAMA_BASE_URL` uses `http://` to a remote API gateway, so the API key travels unencrypted. Checked later the same day: the gateway answers 404 on `https://`, so the URL cannot simply be changed. The gateway owner must offer the API over https first.
- **F5 (found later the same day):** `.env.local` had `OLLAMA_PROPOSAL_MODE=native`, but `llama3:latest` has no tool calling. Every Admin agent recommendation failed with gateway HTTP 400 "does not support tools". `structured` works (reproduced: HTTP 200, valid proposal in 1.5 s). Fix: `OLLAMA_PROPOSAL_MODE=structured` in `.env.local`, then Restart. The agent check now warns on `native`. The one-tool reproduction was too small: with an agent's real tools, `structured` still failed until F6 was fixed.
- **F6 (fixed the same day):** structured recommendations failed with real agents for three reasons. (1) The size check counted Ollama's decoding schema as prompt text, so Graph Analyst (20 tools) was rejected. (2) One union of 20 tool contracts stopped the model runner (HTTP 500), so several tools now share a flat shape. (3) The model filled optional inputs with `null`, so EIF asks once more with the chosen tool's contract. Full validation is unchanged.
- **F7 (fixed the same day):** commit `5afa3a0` nested the lessons and agent steps of the check under the `native` warning, so they were skipped in `structured` mode.
- **F8 (open):** `llama3` invents required IDs (for example `your_ontology_id`) instead of leaving them out, so a reviewer must check the inputs of every proposal.
- **F9 (fixed the same day):** Knowledge Companion found nothing for "bearing". `context.search` reads only saved business-context notes (none on this PC), the agent had no graph search, and 73 of 81 tools had no description for the model. The agent now has the read-only `graph.search`, proposals carry each tool's purpose, and paging inputs are no longer left to the model. Checked in the browser: 32 records.
- **Windchill back (14:03 IST):** polls recovered after 75 failed cycles. Live check with `--run-agents`: 19 passed, 6 warnings, 0 failed. RCA, solution and CAPA summary ran; impact and change summary had no CR in their trigger state.
- **F10 (fixed the same day):** attachments were tracked by file name only. A decision redone for the same change iteration kept its name, so the new files for 00009 were never sent. Each different outcome now gets its own revision name (`-r2`), a change counts as attached only when Windchill lists both files, and the agent check reports missing, older and deleted ones. 00008 and 10016 no longer exist in Windchill; their attribute writes are the recurring `gave_up: 2`.
- **F11 (fixed the same day):** the solution agent now starts in CAPA state Plan (Windchill team's sheet), no longer in Implementation. The first run on 0000010011 showed four faults, all fixed: the prompt's sample part number was copied into answers; the correction round returned only the changed options; a rejected run replaced the accepted recommendation, which cleared the Windchill text; and the 90 s web limit stopped agent runs. The accepted 0000010011 options of 2026-12-10 were overwritten before the fix and survive only as `EIF-SOL-0000010011-cf0402d2.pdf` on the CAPA.
- **F12 (fixed the same day):** a rejected RCA run replaced an accepted RCA, the same fault as in F11. Both agents now share one rule (`rca_agent.to_store`).
- **F13 (fixed the same day):** solution results with a single option were accepted. At least three different options are now required. To keep this workable with `llama3`: two correction rounds, parts named by related changes are accepted, and a faulty extra option is left out and named in the gaps instead of failing the whole answer.
- **F14 (fixed the same day):** CAPA reports were marked attached when the upload was accepted, without reading the list back as changes do (F10). Now each upload is confirmed, and the agent check (`capa_reports`) names reports that Windchill no longer lists. They are not sent again, because a person may have removed them. On 0000010017 two solution reports were accepted but Windchill no longer lists them; the Windchill team was resetting that CAPA.
- **F15 (fixed the same day for `EIF_STATUS`):** a person changing `EIF_*` values in Windchill was not noticed, because those fields are ignored so EIF does not react to its own writes. Setting `EIF_STATUS` back to PENDING on a CAPA now starts its agent again (`orchestrator.reset_to_pending`). Other `EIF_*` edits are still ignored. Moving the CAPA out of and back into the trigger state does start the agent again, if EIF polls (every 120 s) while it is out.
- **F16 (fixed the same day):** a change result ignored the CAPA linked to the change (`ReferenceObjects`) and said that no evidence was linked (change 10019, CAPA 0000010017). The result now gives the CAPA's cause and selected options, what is still missing, and earlier changes and CAPAs on the same parts (`backend/windchill_mcp/linked_quality.py`). The disposition is not changed by a CAPA recommendation, because that is not a test result.
- **F17 (fixed the same day):** the result gave a disposition without the analysis behind it. The decision code passed on only the disposition and one reason, so neither the attachment nor the change could show more. The checks, the options and the dispositions not given are now part of the result.
- **F2:** Windchill attribute names (`EIF_IMPACT_SUMMARY`, `EIF_RCA`, and so on) are a contract with the customer's Windchill type, and are still fixed in code. Make them configurable if a second customer uses other names.
- **F3:** The process view in the frontend does not yet show the new `poller` health. The API returns it.
- **F4:** Run the acceptance check with `--run-agents` once Windchill is up, and add it to the installation acceptance steps.

## Tests

The new tests are `backend/tests/test_windchill_acceptance.py` and three tests in `backend/tests/test_windchill_orchestrator.py`. The related suites (windchill, outcome, plm, orchestrator, attribute, summary, workspace, bom, event_sync, process_status, acceptance) passed: 324 passed, 6 skipped.
