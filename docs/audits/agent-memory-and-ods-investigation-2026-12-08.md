# Decision flow, agent memory and ODS investigation audit - 2026-12-08

Scope: the PLM decision flow (the goal runner and its routes), the agent memory layers (short-term chat memory, long-term Semantic Bridge facts, reasoning traces), and the ODS change-investigation module (`backend/agentic_service/change_investigation.py`). Branch `EIF`; the audit reads the committed code at `f527a18` plus no local changes to these files.

Scope note: the first pass read the memory and ODS code only. The decision goal runner (`goal_runner.py`, `drive()`) was read in a second pass; its findings are in finding 9.

## What was run

| Check | Result |
|---|---|
| `test_agent_memory_postgres`, `test_agent_memory_regressions`, `test_memory_maintenance`, `test_change_investigation`, `test_engineering_ods_package`, `test_semantic_memory_continuity`, `test_context_memory_scope`, `test_lifecycle_memory_regressions` | 47 passed |
| All 21 test files that cover the goal runner or PLM decision routes (`goal_routes`, `plm`, `plm_decision`, `goal_runner`) | Exit 0, no failures; the summary line was not captured in the log, so the exact count is not recorded here |
| Probe of `apply_recommendation` (the recommendation gate) with a valid proposal, with integer evidence and with `None` evidence | Valid accepted; integer evidence raised `TypeError`; `None` refused |

The probe is a one-off script, not a test in the repository.

## Findings

### 1. High: long-term bridge memory is written to Neo4j but read from PostgreSQL, so remembered mappings are never reused

- Write path in production: `backend/graph_service/bridge_publication.py:183` writes `AgentMemoryFact` nodes into **Neo4j** inside the publication transaction.
- Read path: `AgentMemoryService.semantic_bridge_facts()` (`backend/Services/agent_memory_service.py:291`) reads the **PostgreSQL** namespace `agent_memory_fact` (`FACT_NS`).
- Nothing in production writes to that PostgreSQL namespace. The only writer, `record_semantic_bridge_mappings()`, has no caller.
- So `semantic_workflow_service.py:640` always receives an empty list, and the memory scorer never sees an approved mapping.
- The test suite passes because `test_agent_memory_postgres.py` calls the PostgreSQL writer directly and never exercises the publication path.
- `docs/AGENT_MEMORY_AUGMENTATION.md` says that `instance.link` records approved mappings as reusable facts. That is not true of the current code.

**Fix:** choose one store for facts. Either write to PostgreSQL from the publication path, or read from Neo4j. Add a test that publishes a mapping through the real publication path and then reads it back through `semantic_bridge_facts()`.

### 2. High for customer use: the ODS investigation falls back to synthetic demo data

- `_source()` (`change_investigation.py:36`) uses `deploy/standalone/engineering_ods/scenario.json` (the IM-1500 rotor bearing demo) when `CI_INVESTIGATION_SCENARIO` is not set.
- `resolve()` defaults to `evidence_mode='synthetic'`. The result carries that label, and `companion_context.py:277` puts it in the Companion text.
- Nothing refuses synthetic data in a customer environment. A customer who does not configure the scenario path would see a demo change analysed as if it were real.

**Fix:** in customer mode (an explicit flag), refuse the default scenario and require `CI_INVESTIGATION_SCENARIO` to point to a customer source. Show the evidence mode prominently in the UI, not only in the Companion text.

### 3. Medium: the recommendation gate raises an exception on malformed evidence

- `apply_recommendation()` (`change_investigation.py:303`) iterates `r['evidence']` and `a['evidence']` without checking their type.
- Probe result: integer evidence raises `TypeError: 'int' object is not iterable`. `None` is refused correctly.
- A gate that should fail closed should record a problem and refuse. The exception path depends on the caller's error handling, which was not checked.

**Fix:** validate that `evidence` is a list of strings before the set comparison, and add the offending case to the gate's tests.

### 4. Medium: legal hold is enforced for pruning but not for deletion, and nothing can set it

- `prune_expired_sessions()` skips sessions with `legal_hold` (through `keys_expired_before` in `backend/mesh_store.py:91`). Its docstring says so.
- `delete_session()` (`agent_memory_service.py:324`) deletes a session without checking `legal_hold`.
- No code path sets `legal_hold` to true for agent memory sessions. `_touch_session` only copies the existing value forward.

**Fix:** either enforce the hold in `delete_session()` too and provide a way to set it, or remove the claim from the docstring if holds are out of scope.

### 5. Low: stale statements in `docs/AGENT_MEMORY_AUGMENTATION.md`

- The doc describes a local Neo4j adapter that creates constraints on first use. The code is PostgreSQL-only: `sdk_available` is `False`, and `status()` reports `database: eif_registry`.
- "Schedule `prune_expired_sessions()` in the job scheduler" is listed as a remaining enhancement. It is already scheduled by the agentic service lifecycle loop (`backend/agentic_service/app.py`, every `EIF_AGENT_MAINTENANCE_SECONDS`, default 300).
- `GET /api/v1/memory/status` is given as port 8012. The agentic service runs on 8112.
- The "fact recording" statement is wrong; see finding 1.

### 6. Low: two retention clocks

- `AGENT_SESSION_MAX_SECONDS` (default 86400, bounded 60 to 2592000 at startup) controls session expiry and `recent_context`.
- `AGENT_MEMORY_RETENTION_DAYS` (default 30) controls the memory prune.
- An operator can set them to different values without a warning. The doc should say which one governs which data.

### 7. Low: privacy of retained chat text

- `record_chat_turn()` stores the user message (up to 4000 characters) and the assistant response (up to 12000 characters) verbatim in PostgreSQL, until the retention window expires.
- There is no redaction step. The customer data inventory should list this store.

### 8. Decision records: reviewed in the second pass (see finding 9)

- The PLM decision goal runs are stored in `agentic_goal_runs_v1` (`goal_routes.py:52`).

### 9. Decision flow (goal runner `drive()`, `goal_runner.py`)

**9a. Medium: the model's proposal is not checked against the actions offered for that step.** No test in the repository covers this case; I searched for it. `drive()` offers a narrowed `available` list at several points: after a chosen recommendation read only `PLAN` is offered (line 393), after a duplicate read only completion and `NEEDS_INPUT` (line 386), and the completion-only conclusion after retained evidence (line 405). `validate_action()` (line 251) checks the proposal only against `[*tools, PLAN, COMPLETE, NEEDS_INPUT]`, never against `available`. So a proposal for any read tool in `tools` is accepted even when the step offered something narrower. `read_tools()` already excludes mutating and approval-required tools, so the impact is reads outside the narrowed step rather than writes. The fix is one check: the proposal's tool must be in `available`.

**9b. Positive: the PLM decision completion gate is server-side.** `validate_action()` refuses a PLM decision completion unless both `pipeline.reconciliation.evidence` and `pipeline.run.evidence` were read, and refuses completion citing only advisory lessons. Completion result is labelled `model_assisted_advisory` with `semantic_entailment_verified: False`. Read identity is checked against the selected record (`verify_read_identity`). A 401 or 403 from an owning service blocks the run.

**9c. Medium: runs interrupted by a stopped executor are not resumed or classified for review.** A cancelled run is saved with `status='interrupted'` and `error_code='executor_stopped'` (line 489). Nothing in this module resumes it or decides whether its retained evidence can still be trusted. This is the open item from the 2026-12-08 integration notes.

**9d. Low: the goal contract fingerprint includes the controller file.** `contract()` (line 85) hashes `goal_runner.py` into the contract, so a code change makes an in-flight run fail its contract check. This is intended, but operators should expect it on upgrade.

**9e. Low: the budget is counted per loop, not per model call.** `max_decisions` bounds loop iterations; a duplicate or invalid proposal still consumes one (lines 440-445). The duplicate and invalid paths are bounded by the same counter, so a model cannot loop indefinitely.

## What passed

- Scope isolation: memory keys include the scope, and every read filters on `scope`.
- `semantic_bridge_facts()` returns nothing when the ontology is unknown, instead of falling back to all facts.
- The recommendation gate rejects unlisted options, uncited reasons, and options without an assessment.
- Maintenance receipts record each step's status and error type, not raw exception text.
- Memory is off by default (`AGENT_MEMORY_ENABLED=false`) and rejects invalid values instead of guessing.

## Not verified

- Live Neo4j and PostgreSQL behaviour, including the publication transaction and retention against real data.
- Resume behaviour for runs stopped with `executor_stopped` (finding 9c).
- The content of the ODS scenario and whether its synthetic values match any customer data.
- Companion recall quality beyond the unit tests.

## Priority before customer use

1. Finding 1: make bridge memory actually work, with an end-to-end test.
2. Finding 2: refuse synthetic ODS data outside demo mode.
3. Finding 3: fail the gate closed on malformed evidence.
4. Finding 4: settle the legal-hold rule.
5. Finding 9a: check the proposal against the offered action list in `validate_action()`, with a test.
6. Finding 9c: decide how runs stopped with `executor_stopped` are resumed or reviewed.
7. Findings 5 to 8 and 9d to 9e: documentation and low-priority items.
