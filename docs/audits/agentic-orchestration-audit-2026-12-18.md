# Agentic orchestration: what is needed, how, and what is not

Date: 2026-12-18. Branch `EIF` at `f5040f7` (plus the uncommitted learning-history change).

**Question.** Would recording recommendations and outcomes in analytics make the agentic orchestration optimized,
consistent and robust? Which changes are needed, and which are not?

**Method.** Read the code that runs agents, checked the live services and the local PostgreSQL database
(eif_app@localhost), the poller state file and the poller log. This document reports evidence; it is not a release
certificate. Windchill returned HTTP 500 throughout (since 2026-12-17), so no new Windchill runs were observed.

**References.** `docs/AI_AGENTS.md`, `docs/CURRENT_ARCHITECTURE_SEQUENCE.md`, `docs/AGENT_MEMORY_AUGMENTATION.md`,
`docs/GOVERNED_LEARNING.md`, and the earlier audit `windchill-ontology-orchestration-alignment-2026-12-17.md`.

## Two orchestrations

EIF runs agents in two separate ways.

| | Agentic Control | Windchill quality process |
|---|---|---|
| Code | `agentic_service/router.py`, `goal_runner.py`, `catalog_loader.py` | `windchill_mcp/orchestrator.py`, run by `poller.py` |
| Agents | 32 in the live catalog (84 tools, 6 workflows) | impact analysis, root cause (RCA), solution recommendation, learning (change and CAPA summary) |
| Started by | a user, a page or the Knowledge Companion | the Windchill lifecycle state of each change and CAPA |
| Tool allowlist, approval contracts | yes | no; the agents call their own reads |
| Telemetry (`agentic_observability`) | yes: 109 records (companion 68, tool 13, kpi-answer 9, workflow 7, ontology agents 12) | **none** |
| State | PostgreSQL (`agentic_goal_runs_v1`, workflows) | poller state file (`process`), plus result registries in PostgreSQL |

The state-driven design of the quality process is right for Windchill: each agent runs once per record, state and
edit, and its output is a draft for a person. The gaps below are about what each side can see and how failures recover.

## Evidence

| Check | Result |
|---|---|
| Quality-process records in the poller state | 57: RCA done 8; solution done 3; impact done 3, failed 1; **learning done 1, failed 8**; 33 in states with no agent |
| Learning failures | All 8 on 2026-12-17 between 04:23 and 04:30 UTC. That is before `9d52525` (real part numbers given to the model, 10:24 IST) and the B2 retry fix (`717b2a4`). Each reached 3 attempts and now waits for a Windchill edit. |
| Approved lessons (`windchill_lessons`) | **0**. The lesson feedback into later RCA and solution runs has had nothing to feed. |
| Stored results | RCA 23 (23 passed checks); solutions 13 (10); summary reports 9 (2) |
| Agent-action reviews (`agentic_recommendations_v1`) | 15, not read by analytics |
| Poller log since the 01:13 restart | Every cycle ends `Poll cycle failed and will retry: WindchillMCPError … HTTP 500` at the first step |
| Handoffs (`config/agent-handoffs.json`) | Loaded, validated and shown as `can_handoff_to`. Nothing at runtime reads them; the companion and the KPI route call agents directly. |
| `docs/AI_AGENTS.md` | Lists 28 roles and 53 tools (October); the live catalog has 32 and 84 |

## Needed

Ranked by effect. Each item reuses existing code.

| # | Finding | Why it matters | How |
|---|---|---|---|
| N1 | **Records that gave up never rerun after a fix.** A failed agent stops after `WINDCHILL_AGENT_MAX_ATTEMPTS` and waits for a Windchill edit. A code or prompt fix does not reach them. | 8 of 9 learning runs are stuck, so there are 0 lessons. Self-learning cannot start. | Give each agent a definition version in `orchestrator.py` and store it in the entry, the same way `FINGERPRINT_VERSION` works today. A failed entry recorded under an older version runs again once, with its attempts reset. The existing manual request (`process_requests`) stays. |
| N2 | **One Windchill failure skips the whole cycle.** Discovery raises first, so later steps are skipped too, including those that need only EIF (instance linking, ontology merge preview). | While Windchill is down, EIF-side work stops for no reason. | In `poller.run`, run the EIF-only steps in their own guarded block after a failed Windchill step, as the agent, merge and linking steps already are among themselves. Steps that read or write Windchill stay skipped. |
| N3 | **Quality agents are invisible to Agentic Control and analytics.** They write no telemetry and are not catalog agents. The activity snapshot reads only `accepted` and `created_at` from their results, with no duration. | Admin, the agent-runs report and the KPI Decision Assistant cannot show their runs, durations or failures. One place to see all agents is the consistency asked for. | Wrap the four `change-intelligence` POST routes in the same `telemetry.start` / `_agent_io` used by `/kpi-answers`. Then the `eif-agent-runs` profile includes them with no new code. Add the four as catalog agents (display, tags "Quality process"), with their routes as read tools, so they appear in admin. |
| N4 | **Recommendation content is not in analytics.** The recommended option, the selected option, the confirmed cause and the change disposition stay inside the result records. | Recommendation quality cannot be measured: acceptance rate, dispositions per part, time to review. This is the data an advisory system needs to improve. | Extend `activity_snapshot.RESULTS` with codes only: option ids recommended and selected, whether they match, the disposition value, and the reviewer decision. Free text stays excluded, as that module requires. Add a profile, and track disposition and selection in its `history` section (the generic history tables need no change). |
| N5 | **State values are not one vocabulary.** "Open" and "OPEN" are counted as two states; newer CAPA states are display names. | Every count, duration and learned pattern by state is split. | Add a value map per property to `config/windchill-ontology.json` and apply it in `windchill_snapshot` before the snapshot and history read the values. |
| N6 | **No time limit per poller cycle for agents.** Agents run one after another, each with a 600 s client timeout. | A burst of records can delay discovery and the write-back of approved results for a long time. This is a risk, not yet observed: the log since the restart has no agent runs. | Add a setting such as `WINDCHILL_ORCHESTRATOR_CYCLE_SECONDS`. When it is used up, the remaining records wait for the next cycle; their entries already hold the progress. |
| N7 | `docs/AI_AGENTS.md` is out of date. | Operators and reviewers read the wrong inventory. | Regenerate the counts from `/api/v1/agents`, `/tools` and `/workflows`, and add the quality-process table above. |

**Order.** N1 first: it unblocks the learning loop and costs least. Then N2 and N3 (robustness and visibility).
Then N5 before N4, so recommendation metrics are counted on clean values. N6 and N7 last.

## Not needed

| Proposal | Why not |
|---|---|
| A new orchestrator, or moving the quality process into the Agentic Control workflow engine | The lifecycle-state trigger matches how Windchill works, and its run-once rules are tested. Registration and telemetry (N3) give the visibility without a rewrite. |
| Enforcing handoffs at runtime | Routing is decided in code, not by a model choosing the next agent, so there is nothing to enforce. Keep `agent-handoffs.json` as the IIF-form description. It becomes needed only if a model is allowed to delegate. |
| Publishing lessons to Neo4j or OSLC for GraphRAG now | There are 0 approved lessons. Do it after N1 produces lessons and reviewers approve some; until then it publishes nothing. |
| Model training or automatic lesson promotion | `GOVERNED_LEARNING.md` and `dt-self-learning-review` rule both out. Learning stays receipted lessons that a person approves. |
| New history or fact tables for recommendations | The generic history tables (migration 022) and the profile mart cover it (N4). |
| A PDF for the learning report | Optional. The RCA, solution and change impact PDFs cover what is attached to Windchill. Add it only if quality reviewers ask for one. |

## Answer to the question

Recording recommendations and outcomes (N4) helps **consistency** and makes **learning measurable**. On its own it
does not make the orchestration robust or optimized:
- robustness needs N1, N2 and N6;
- visibility needs N3;
- clean measurements need N5.

"Optimized" would mean feeding measured outcomes back into prompts or routing. Nothing does that today, and it should
wait until N1, N3 and N4 have produced enough reviewed data.

## Applied (same day)

| # | Done |
|---|---|
| N1 | `windchill_mcp/orchestrator.py` has `AGENT_VERSIONS`; each progress entry stores `agent_version`. A record that gave up under an older version runs one more round of attempts, then waits for an edit again. Finished results are not rerun. The learning agents are version 2 (the 2026-12-17 part-number and retry fixes), so the 8 learning records that gave up run again on the first cycle that can read Windchill. Tests: `test_windchill_orchestrator.py` (two new tests), 73 orchestrator and poller tests passed. |
| N1, model outage | Seen live right after N1: all 8 records reran, then failed on the model gateway (HTTP 500), which would use up the new attempts. The RCA, solution and learning agents now return `model_unavailable`. The orchestrator then marks the record `waiting` without using an attempt, as it does when Windchill is unreachable. Before this, an RCA or solution run during an outage was recorded as done with no draft and never retried. Learning agents are version 3. Live after the restart: the learning records show `waiting` while the gateway fails. |
| N2 | `windchill_mcp/poller.py` has `run_eif_only_steps` (ontology merge preview, instance linking, each guarded on its own). When a Windchill step fails, the cycle records the failure as before and then still runs these steps and saves state; health counts the cycle as failed once. Steps that read or write Windchill stay skipped. Test: `test_eif_only_steps_run_when_a_windchill_step_fails`. |
| N6 | `WINDCHILL_AGENT_CYCLE_SECONDS` (default 900, 0 = no limit, in `config/settings-catalog.txt`). Once a cycle has used that time, it starts no more agents; a run that started finishes, and each cycle starts at least one. Records left over run first on the next cycle (oldest run first), and a person's rerun request is kept for them. Observed before the fix: llama3 takes 90–220 s per model call and up to 3 calls per report, about 9 minutes a record. |
| Learning check | Seen live on CAPA 0000010012: a record with no affected parts was always rejected, because every lesson had to name a part from an empty list. Such a report now passes without lessons and lists the gap "No lessons are kept: the record lists no affected parts." Lessons are stored and reused by part, so there is nothing to keep. Learning agents are version 4. Then seen on CAPA 0000010018: the model rightly wrote "not shown" for Root cause and Related changes (the evidence has neither), and the check rejected it for citing nothing. A section may now say "not shown" with no evidence; it is listed as a gap. Any other text still needs evidence. Empty placeholder lessons are dropped. Learning agents are version 5. |
| Agent service outage | Seen during a restart: the poller kept calling the stopping agent service, and 4 records lost an attempt to `ConnectError` or `ReadError`. Connection and read errors to EIF's own agent service now make the record wait without using an attempt. A timeout still counts as an attempt, so a hanging run cannot retry forever. |
| Saved progress | The poller saved its state only at the end of a cycle; the last save was 07:41. The restarts cut cycles short and lost their progress, including the acceptance of CAPA 0000010012 at 08:19 (the report itself was kept in PostgreSQL). The orchestrator now saves the state after each agent run, using the same atomic write. Rerun requests are in their own queue file, so they are not overwritten. An outcome of "not shown" now needs no citation, like a section. Learning agents are version 6. |
