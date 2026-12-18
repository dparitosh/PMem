# Windchill integration runbook

**Status (2026-12-09):** implemented and run against a live Windchill server. EIF **reads** from Windchill through the Windchill MCP server. EIF publishes its outcome as a JSON file and a PDF in an outbox folder. The files are attached to the same change in one of two ways, chosen in `.env.local`:

- `WINDCHILL_ATTACH_ENABLED=false` (default): EIF writes nothing to Windchill; a Windchill job attaches the files.
- `WINDCHILL_ATTACH_ENABLED=true`: EIF attaches them itself with the MCP tool `wc_attach_file`. This is EIF's only write to Windchill.

```
Windchill  ──REST──►  Windchill MCP server (Windchill VM)  ──►  Azure APIM /wc-mcp  ──►  EIF poller
                                                                                           │
Windchill  ◄── attach job (customer) ◄── outbox folder: <change>-<iteration>.json / .sha256 / .pdf
```

- Windchill never calls EIF and stores no EIF address or token.
- If EIF is down, Windchill works as usual; EIF catches up on the next poll.
- The EIF result is advisory. The change board still approves in the Windchill workflow.

Contents

1. Who does what
2. How the flow works
3. Windchill tasks
4. Azure / APIM tasks
5. EIF tasks
6. Outcome files (contract `eif-windchill-outcome-v1`)
7. Technical queries to check each input
8. Check the whole flow
9. Troubleshooting
10. Known limits

---

## 1. Who does what

| Party | Does |
|---|---|
| Windchill administrator | Read-only service account, REST services, MCP server, `EIF_SOURCE_ID` attribute, attach job (section 3) |
| Quality team | Records the escape point on the CAPA (section 3, task 5) |
| Azure team | Publishes the MCP server at `/wc-mcp`, subscription key, IP allow list (section 4) |
| EIF administrator | Settings, secrets, PLM source registration, outbox folder (section 5) |
| EIF reviewers | Approve the EIF change request in **Change Control** |

---

## 2. How the flow works

The poller (`backend/windchill_mcp/poller.py`) starts with EIF services when `WINDCHILL_MCP_ENABLED=true` (`start-eif-services.ps1`; **Stop** ends it). If it cannot start, EIF keeps running and prints a warning. Each cycle (default every 120 s):

1. **Discover.** Reads change requests with `LastModified` after the last checkpoint. The first run looks back `WINDCHILL_MCP_DISCOVER_SINCE`, or 7 days. A change already recorded is read again when it is edited. It is also read again when a CAPA that shares one of its affected parts is edited (newest 100 CAPAs, compared with a separate CAPA checkpoint; the CAPA service ignores a `LastModified` filter). A new iteration, BOM or evidence makes a new event and the change starts again at `recorded`; the earlier tracking id is kept under `previous`. The same content is answered as already recorded.
2. **Read.** Reads each change with its affected objects. A change with no affected objects is skipped and logged until it is edited.
3. **Parts and BOM (only if `WINDCHILL_BOM_ENABLED=true`).** For each affected part, reads the whole structure: every level of parts it uses (down) and every level of parts that use it (where used, up), each part in the view of its own version, for example `B.2 (Design)`. Down is one `wc_invoke_action` call per affected part: `ProdMgmt` `Parts('<OID>')/PTC.ProdMgmt.GetPartStructure` with `$levels=max`, read only. If that call fails or the part has no OID, down is read like up. Windchill returns the latest iteration of every revision of a part number (live: SHAFT-1500 Design has B.2, C.1 and D.1); only the revision the walk reached is followed, starting from the affected revision, so the where-used of B.2 does not include assemblies of C.1. Each revision is its own graph node, `number:revision` (`SHAFT-1500:B`; the iteration and view stay in `revision` and `view`), and a change `IMPACTS` the revision it names. For each affected part, every revision Windchill returns in that view is added, each newer revision `DERIVED_FROM` the one before (mapping pack 1.3.0). Windchill usage links point to the child part, not a child revision, so where-used lists every parent revision that uses it (live: SHAFT-1500:B is used by ASM-ROT-1500 B, C and D). Up is read one level at a time, in batches of 25 parts per `wc_query` (`(Number eq 'A' or Number eq 'B' ...) and View eq 'Design'`). Checked live on 2026-12-18 for HS-101000: both reads gave the same 75 parts and 79 links, in 3 calls instead of 9. Each BOM link (`HAS_PART`) carries the usage link's `quantity` and `line_number` (mapping pack `windchill-change` 1.2.0); they are stored on the link's assertion in the graph, next to its source key. A link found only by the where-used read has none, because that read names no usage link. There are no level or view settings; a safety stop at 10,000 parts marks the event as cut short.
4. **Evidence.** If the change has `EIF_SOURCE_ID`, reads that EIF investigation (`GET /api/v1/change-intelligence/investigations/{id}`). Reads CAPAs and takes an `Escape point:` line from any CAPA that shares an affected part number with the change (recorded under the CAPA number, for example `0000010008`). Builds a CEIM decision projection (`backend/windchill_mcp/decision_projection.py`).
5. **Record.** Posts the change as a PLM event (`POST /api/v1/pipeline/speed/plm/sources/{source_id}/events`). The event id carries the change iteration and digests of the BOM and the evidence, so a changed BOM or new evidence makes a new event.
6. **Prepare.** `POST .../events/{tracking_id}/prepare` with `EIF_PLM_PROCESSING_JOB` (default `semantic-source-validation:1.1.0`). EIF opens a change request in **Change Control**.
7. **Approve (people).** Reviewers accept, authorize, run and verify it in Change Control. The poller never approves.
8. **Decide.** The poller starts the decision (`POST /api/v1/plm-events/{tracking_id}/decision`). Before approval EIF answers 404 and the poller retries next cycle.
9. **Publish.** When the decision completes and `WINDCHILL_OUTBOX_DIR` is set, the poller writes the outcome files (section 6).
10. **Attach (only if `WINDCHILL_ATTACH_ENABLED=true`).** The poller checks the JSON's SHA-256, then calls `wc_attach_file` for the `.json` and the `.pdf` on the change (`WINDCHILL_ATTACH_OBJECT_TYPE`, default `CR`). Each file is sent once; a failure is retried next cycle. A file changed on disk is not attached and the change goes to `needs_review`.

A recommendation needs both findings: **occurrence cause** (from the EIF investigation) and **escape point** (from the investigation or a CAPA line). Without both, the outcome is **"needs evidence"**.

Progress is kept in `WINDCHILL_MCP_STATE_FILE` (default `data/windchill/poller-state.json`): the change and CAPA checkpoints, each change's affected part numbers, and its stage (`recorded`, `awaiting_approval`, `needs_review`, `decision_started`, `outcome_written`, `attached`).

### What EIF reads from a change

| Event field | From the change |
|---|---|
| `change_id` | `Number` (with evidence: `urn:windchill:change:<Number>`) |
| `event_id` | `Number`-iteration (plus `-e<digest>` with evidence) |
| `object_id` | `ID` (change OID) |
| `revision` | `Iteration`, else `Revision`, else `v` + the number at the end of `VersionID` |
| `records` | number, name, state, affected object IDs (up to 200), one CEIM `ChangeRequest` record (mapping pack `data/ceim/mapping-packs/windchill.json`) |
| `issue_id` | `EIF_SOURCE_ID`, else the change number |

### 2.1 Parts and BOM into the graph

With `WINDCHILL_BOM_ENABLED=true` the change event also carries the parts and documents the change affects and the BOM around those parts (`backend/windchill_mcp/bom_sync.py`). They reach the graph through the same governed path as the change: validation against the Windchill mapping pack, approval in **Change Control**, then publication. Nothing reaches the graph without approval, and nothing is written to Windchill.

Windchill reads (GET, `wc_query` on `ProdMgmt/Parts`):

- Down: `Number eq '<part>' and View eq '<view>'`, expand `Uses($expand=Uses)` (usage links naming each child part).
- Up (where used): the same filter, expand `UsedBy` (the parent parts; only parents in the same view are kept).

Mapping pack `data/ceim/mapping-packs/windchill.json` (version 1.1.0):

| Windchill | Graph (CEIM) | Id |
|---|---|---|
| Change request | `Change` | Windchill number, for example `00008` |
| Part | `Part`: name, part number, revision, state, view | Windchill number, for example `SHAFT-1500` (one node per number; the view read is an attribute) |
| Affected document (for example an operation) | `Document`: name, revision | Windchill number, for example `OP-020` |
| CAPA (escape-point evidence) | evidence record | Windchill number, for example `0000010008` |
| Usage link | parent `HAS_PART` child | — |
| Affected object | change `IMPACTS` part or document | — |

Example, read live for change 00008: 00008 `IMPACTS` SHAFT-1500, BRG-6206-CN and OP-020; ASM-ROT-1500 `HAS_PART` SHAFT-1500 and BRG-6206-CN; IM-1500 `HAS_PART` ASM-ROT-1500.

Limits: siblings of an affected part (other children of its parent) are not read; quantity and line number are not carried, because CEIM 0.1 links have no properties. When the part limit is reached, the event is marked `structure_truncated`.

---


### 2.1a Read a change again, or replace an older graph load

- **Read one change again on demand** (for example after a mapping change). The running poller picks it up on its next cycle and records a new event, which needs approval in Change Control:

  ```powershell
  backend\.dt_venv\Scripts\python.exe -m backend.windchill_mcp.poller --reread 00008
  ```

  The command only queues the number (`data/windchill/reread-requests.txt`, next to the state file); the poller owns its state. It needs the same environment as the poller (`WINDCHILL_MCP_ENABLED=true` and the other settings).
- **Replace an older graph load.** On a Data Flow run's publication request in Change Control, fill in **Replace graph scope** with the older scope (for example `ceim-windchill-bb66518cb9e42a1f7ec4777b`). Only a scope of the same CEIM standard is accepted. The request then reads "Replace graph scope ... nodes not in it are retired from that scope" and goes through accept, authorize and publish as usual. On publish, nodes of that scope that are not in the run lose their graph label, and those left with no links are deleted. Use it only with a run that holds the complete content the scope should have.

Used on 2026-12-10 to retire the first BOM load's old identifiers (`SHAFT-1500@Design`, `doc:OP-020`): 00008 was read again, processed (CR-2026-000017, CO-2026-000012) and published into its old scope (CR-2026-000020). The scope now holds only Windchill numbers.

### 2.1b Live part and BOM questions (Ask an agent)

The **Windchill Parts and BOM** agent (Admin > Agents & workflows > Ask an agent) can read parts and BOMs straight from Windchill, also for parts no change has touched (`backend/windchill_mcp/part_lookup.py`). Nothing is stored, approved or written, and the parts do not enter the graph.

| Agent tool | Route (agentic service, graph read access) | Returns |
|---|---|---|
| `windchill.parts` | `GET /api/v1/change-intelligence/windchill/parts?query=bearing 6206` | parts whose number or name contains every word, one row per view, up to 200 |
| `windchill.bom` | `GET /api/v1/change-intelligence/windchill/parts/{number}/bom?view=` | all levels below the part with level, parent and quantity, up to 500 lines and 20 levels |

The agent has only these two tools, so a small model picks the right one. Knowledge Companion also has them, but with many searches to choose from it may search the graph instead.

Without a view the Design view is read, or the part's only view. Both use `wc_query` on `ProdMgmt/Parts` (GET); the gateway's `wf_` BOM tools are not used because the server does not mark them read only. `WINDCHILL_LOOKUP_TIMEOUT` (seconds, default 60) limits one question. The lookup uses the poller's connection settings, so it needs `WINDCHILL_MCP_ENABLED=true`.

### 2.2 Escape point: EIF proposes, quality confirms

A permanent correction is recommended only when both the occurrence cause and the escape point (why the defect was not caught) have evidence. Quality can supply the escape point in either of two ways:

1. **In EIF (recommended).** Open the investigation (Change Impact, Engineering investigation, tab Evidence). EIF proposes an escape point from the failed occurrence evidence, for example QIF-117-001 out of tolerance on lot 24-117. A quality reviewer edits it, ticks "I reviewed this escape point and its evidence" and confirms with a personal approval key (role `rca_reviewer`). The confirmation, with the reviewer and time, becomes record `EIF-ESCAPE-<case>`. A proposal on its own is never evidence.
2. **In Windchill.** Add a line `Escape point: <text>` to the CAPA Description or Request Additional Information and save.

Either way, the next poll reads the change again and records a new event, which needs approval in Change Control.

With `WINDCHILL_ESCAPE_WRITE_ENABLED=true`, EIF also adds the confirmed text to the Description of each CAPA that shares an affected part and has no `Escape point:` line yet, as `Escape point: <text> (proposed by EIF, confirmed by <name>, <date>)`. Each CAPA is written once. This needs edit rights on CAPAs for the MCP account. Default `false`: quality copies the text into Windchill if they want it there.


### 2.3 Root cause analysis (NC, problem report, CAPA)

In EIF: Recommendations, tab **Root cause analysis**. Pick a nonconformance, problem report or CAPA read live from Windchill, then **Run root cause analysis**. Nothing is written to Windchill.

1. **Evidence** (`backend/windchill_mcp/rca_evidence.py`, read only). Each fact is numbered (E1, E2, ...) and names its source by Windchill number or EIF record id:
   - the record: problem text, type and code, dates, containment, and the lot or serial of each affected object;
   - other NCs, problem reports, CAPAs and change requests that share an affected part, and the operations and specifications those changes name (for example OP-020, PP-SHF-001);
   - each affected part: revision, state, make or buy, `EIF_` material and dimension attributes, and the parts it uses and is used in;
   - manufacturing process plans and operations (`QMS`) whose name matches an affected part;
   - EIF measurements and tests for related changes that name an EIF case, with other lots marked as comparison lots.
2. **Draft** (`backend/agentic_service/rca_agent.py`). The configured model proposes a problem statement, 3 to 7 candidate causes by category (material, method, machine, measurement, design, people, environment), each with a why-chain, the evidence for and against, and the check that would confirm it. It also names the occurrence cause and the escape point, or leaves either empty when the evidence does not show it, and lists the evidence still needed.
3. **Gate.** Every statement must cite evidence that exists. Categories and statuses come from fixed lists. The occurrence cause and escape point must be listed causes, and cannot be ruled-out ones. A failing draft gets one correction round. If it still fails, or there is no model, only the evidence map is shown.
4. **Confirmation.** A quality reviewer edits and confirms the occurrence cause and the escape point with a personal approval key (role `rca_reviewer`). The draft on its own is never a finding.

API (agentic service): `GET /api/v1/change-intelligence/rca/records`, `POST /rca/{NC|PR|CAPA}/{number}` (run), `GET /rca/{kind}/{number}` (last analysis), `POST /rca/{kind}/{number}/confirmation`. Analyses are stored in PostgreSQL namespace `windchill_rca_analyses`. Output budget: `RCA_LLM_MAX_OUTPUT_TOKENS` (default 8000).

Live run on 2026-12-10: NC-IM-0001 (29 facts) and CAPA-IM-0001 (28 facts) both passed the gate. Both name the occurrence cause as the shaft bearing seat on lot 24-117 ground out of tolerance (30.032; comparison lot 24-118 at 30.015 conforming). For NC-IM-0001 the escape point is left open because the evidence does not show it. For CAPA-IM-0001 it is a "possible" cause.

### 2.4 Quality process orchestration

With `WINDCHILL_ORCHESTRATOR_ENABLED=true` the poller reads every CAPA and change request each cycle (all pages) and starts the agent for its Windchill state (`backend/windchill_mcp/orchestrator.py`): CAPA Investigation runs the RCA agent; change AI_PENDING (display name AI PENDING; matched on either) reports its impact assessment stage, while a plain Open change starts no agent; CAPA Plan runs the solution agent (2.5); change Resolved and CAPA Closure run the learning agent (2.6). An agent runs once per record, state and Windchill edit; a failing agent is tried at most 3 times per edit. Progress is in the poller state under `process` and shown in the Root cause analysis tab (`GET /api/v1/change-intelligence/process/status`).

All Windchill reads follow paging (`event_sync.read_all`): parts and documents come 25 per page.

**Run again on request:** set `EIF_STATUS` back to PENDING on a CAPA that is still in Investigation or Plan. On its next poll (every `WINDCHILL_MCP_POLL_SECONDS`, 120 by default) EIF runs that agent once more and writes the new result and report. If the new run gives no accepted result, the earlier accepted one is written back.

### 2.4a Linked CAPA and past records in a change result

When EIF writes the result of a change, it reads the CAPAs linked to the change as reference objects, and the other changes and CAPAs on the same parts.

- **Linked CAPA:** its cause, escape point and selected options are shown with their source and review status. If the decision had no EIF case to check, the reason names the CAPA and lists what is missing. The disposition stays `needs_evidence` until results are recorded.
- **Disposition analysis:** the result file, the PDF (section 3) and the Outcome tab show the checks behind the disposition, the disposition of each option and the dispositions not given (`backend/windchill_mcp/disposition.py`). It explains the decision and does not change it. The change's `EIF_IMPACT_SUMMARY` holds only 500 characters, so it gives the number of checks met and points to the report.
- **Past records:** up to 12 are listed with the decision EIF wrote on them. Changes with the same title are pointed out as possible repeats.
- A result written earlier is not changed. If Windchill cannot be read, the result waits for up to three cycles and is then written with a note.

### 2.5 Solution recommendation (CAPA in Plan)

`backend/agentic_service/solution_agent.py`, button **Recommend solutions** in the Root cause analysis tab, and started by the orchestrator when a CAPA is in Plan (it runs the RCA first if there is none). Inputs: the RCA evidence, the CAPA plan and actions (`Plan($expand=Actions)`), and for each affected part the where-used chain up the BOM to the top assembly (batched, up to 10 levels) and its children. Output: 3 to 8 containment, correction, corrective or preventive options, each naming the causes it addresses, the parts and assemblies it touches, cited evidence, effort, risk and verification; plus a recommended set. The gate checks action types, cause ids (not ruled out), evidence ids and part numbers against the structure, and requires the occurrence cause and escape point to be covered. A reviewer (`rca_reviewer`) selects the options. Stored in namespace `windchill_capa_solutions`. API: `POST|GET /api/v1/change-intelligence/solution/CAPA/{number}`, `POST .../selection`.

Live 2026-12-10, CAPA-IM-0001: 30 facts, where-used SHAFT-1500 → ASM-ROT-1500 → IM-1500; 6 options accepted (hold and sort lot 24-117 shafts and the rotors and motors built from them; disposition; recalibrate OP-020; seat-diameter release gate for the escape point; confirm fit by test; housing material as a separate preventive track).

### 2.6 Summary reports and lessons learned (change Resolved, CAPA Closure)

`backend/agentic_service/summary_agent.py`, panel **Summary reports** in the Root cause analysis tab, started by the orchestrator when a change is Resolved or a CAPA reaches Closure. The change summary reads the change and affected objects, the EIF impact outcome from the outbox (decision, rationale, Change Control steps), related NC, PR and CAPA records on the same parts, and their RCA and solutions in EIF. The CAPA summary reads the CAPA, its plan and actions with effectiveness measures, the confirmed RCA, the selected options and related changes with their outcomes. The model writes a cited summary, sections, an outcome (change: implemented as assessed, with deviations, not shown; CAPA: effective, partly, not effective, not shown) and lessons tied to parts. A reviewer (`rca_reviewer`) approves the report and chooses the lessons to keep (namespace `windchill_lessons`, by part); kept lessons are added as evidence to later RCA and solution runs on those parts. Reports: namespace `windchill_summary_reports`. API: `POST|GET /api/v1/change-intelligence/summary/{CR|CAPA}/{number}`, `POST .../approval`.

### 2.7 EIF attributes and reports written back to Windchill

`backend/windchill_mcp/attribute_sync.py`, with `WINDCHILL_ATTRIBUTE_WRITE_ENABLED=true` (off by default), after each orchestrator cycle. Sequence agreed with the Windchill team (2026-12-10): write the outcome attributes (EIF_STATUS stays PENDING), attach the report, then set the completed status.

| Object / state | Attributes | Report attached | EIF_STATUS when done |
|---|---|---|---|
| CAPA Investigation (RCA agent) | `EIF_INV_SUMMAY` (spelled so in Windchill), `EIF_RCA`, `EIF_SOURCE_ID` | Investigation Outcome Report PDF (`EIF-RCA-<capa>-<id>.pdf`) | COMPLETED_INVESTIGATION (`WINDCHILL_EIF_RCA_STATUS`) |
| CAPA Plan (solution agent) | `EIF_SOLU_OPTIONS`, `EIF_RECOMM_OPTION`, `EIF_SOURCE_ID` | Solution Options Report PDF (`EIF-SOL-<capa>-<id>.pdf`) | COMPLETED_IMPLEMENTATION (`WINDCHILL_EIF_SOLUTION_STATUS`) |
| Change request AI_PENDING (impact) | `EIF_IMPACT_SUMMARY`, `EIF_SOURCE_ID` (EIF CR number) | Change Impact Assessment Record PDF (outbox) | COMPLETED_IMPACT |

Until a result exists the status is PENDING; an agent that could not produce one gives FAILED (earlier text is cleared). Agentic orchestration: accepted results are approved under the Windchill object's owner (`CreatedBy`); a reviewer's confirmation in EIF is used when there is one. The change result needs the Change Control outcome. Windchill rules (checked live 2026-12-10): EIF_STATUS is an enumeration, text holds 500 characters (cut with a pointer to the EIF report), a change request is written only while reserved and with its subtype. Each step is recorded, so a failed attachment resumes without rewriting the attributes; a refused value set stops after 3 attempts. EIF's own writes are not taken for user edits. Change resolved and CAPA closure (learning agent) write nothing back.

### Task 1. Read-only service account

1. **Site → Utilities → Participant Administration**: create a service user, for example `svc_eif_reader`, and a group `EIF Readers` containing it.
2. Add the group to the product, library and quality contexts EIF may see (context → **Team** → **Add Members**, reader role).
3. **Site → Utilities → Policy Administration**, domain of those contexts: grant **Read** and **Download** to `EIF Readers` on Change Request (`wt.change2.WTChangeRequest2`), Part (`wt.part.WTPart`), operation / process-plan objects if MPMLink is used, and CAPA.
4. Grant no Modify, Create, Delete, Set State or Revise.

Done when: the account opens a change, its Affected Objects and a CAPA, and cannot edit anything.

### Task 2. REST services and MCP server

1. Windchill REST Services (WRS) enabled, with the `ChangeMgmt` and `CAPA` domains, and `ProdMgmt` if the BOM load is used.
2. The MCP server on the Windchill VM publishes `wc_query` and calls WRS as the service account (or with its own managed credential).
3. No EIF URL or token is stored on the Windchill VM.

Done when: queries 7.1, 7.3 and 7.5 return data.

### Task 3. Attribute `EIF_SOURCE_ID` on Change Request

1. **Site → Type and Attribute Management → Manage Types → Change Request** (or your subtype).
2. **New Attribute**: internal name `EIF_SOURCE_ID` (exact), display name "EIF Case ID", String, length 64, not required.
3. Add it to the Create, Edit and Information Page **layouts**.
4. If it does not appear in OData, add it to the WRS `ChangeMgmt` domain configuration.

Users fill it with the EIF case id (for example `CHG-INV-031`) when a change belongs to an EIF investigation.

Done when: query 7.3 returns `EIF_SOURCE_ID`.

### Task 4. Affected objects on every change

- Each change EIF should analyse has its parts and operations on the **Affected Objects** tab.
- Optional: a workflow check that blocks submitting a change without affected objects.
- Nothing else is needed for discovery: saving a change updates `LastModified`.

### Task 5. Escape point on the CAPA (quality team)

1. Open the CAPA whose affected objects share at least one part with the change.
2. **Edit**. In **Description**, **Request Additional Information** or **Review Additional Information**, add a line that starts exactly with `Escape point:`, for example:
   ```
   Escape point: final inspection did not measure shaft diameter on Lot 24-117
   ```
3. **Save**, and check that the CAPA's modified date changed.

The **Investigation** tab and **Summary** are not exposed by the Windchill API; EIF cannot read text entered only there. Optional request to the MCP team: expose the Investigation tab.

### Task 6. Attach the outcome files

Pick one, and set `WINDCHILL_ATTACH_ENABLED` to match.

**Option 1: EIF attaches (`WINDCHILL_ATTACH_ENABLED=true`).** Nothing to build in Windchill. The MCP server must publish `wc_attach_file` with the arguments `object_type` (CR, CN, PR, CAPA, NC, PART, DOCUMENT), `number`, `file_name`, `content_base64`, `confirm`. The Windchill credential the MCP server uses needs **Modify Content** on Change Request. Done when: after a decision, both files are on the change's **Attachments** tab, once.

**Option 2: Windchill job attaches (`WINDCHILL_ATTACH_ENABLED=false`).** EIF stays read-only. Build the job below. The customer script `Send-WcAttachment.ps1` (calls `wc_attach_file`) can be its upload step: `Send-WcAttachment.ps1 -File <file> -ObjectType CR -Number <change>`.

#### Option 2 job

**Input:** the shared outbox folder EIF writes to (`WINDCHILL_OUTBOX_DIR`, for example `\\fileserver\eif-outbox`). See section 6 for the files.

**Account:** its own account, for example `svc_eif_attach`, with **Modify Content** on Change Request only. Not the EIF reader account.

**Every 5–10 minutes:**

1. List `*.json` in the folder.
2. Compare the file's SHA-256 with the `.sha256` file. Mismatch: move the files to `rejected\` and log.
3. Read `windchill.change_number`, `windchill.object_id` and `windchill.iteration` from the JSON.
4. Find the change. If its current iteration differs, move the files to `stale\` (EIF will publish an outcome for the new iteration).
5. If an attachment with the same file name already exists, skip (safe to rerun).
6. Attach the `.json` and `.pdf` as **secondary content** on the change, comment "EIF advisory outcome".
7. Move the three files to `done\`.

**Build options:**

| Option | How |
|---|---|
| A. Windchill Java (recommended) | Scheduled queue task; `ContentServerHelper.service.updateContent(...)` with `ApplicationData` role `SECONDARY`, in a transaction |
| B. External script | Scheduled task calling the WRS content upload actions on the change request; confirm your WRS version supports attachments on change objects |

Done when: a test outcome appears once on the change's **Attachments** tab, a second run adds nothing, and an outdated file lands in `stale\`.

### Task 7. Approval

No change. The change board approves in the normal Windchill workflow. Optional: a workflow step "Review EIF outcome attachment" before CCB approval.

### Task 8. Test data

In a test Windchill, 2–3 change requests with affected objects and `EIF_SOURCE_ID`, each with a CAPA on a shared part carrying an `Escape point:` line. Send the change numbers to the EIF administrator.

### Windchill checklist

| # | Task | Kind | Done when |
|---|---|---|---|
| 1 | `svc_eif_reader` and ACLs | Admin | Reads, cannot edit |
| 2 | WRS domains and `wc_query` | Server | Queries in section 7 return data |
| 3 | `EIF_SOURCE_ID` | Type and Attribute Management | Value in OData |
| 4 | Affected objects | User rule | Every EIF change has them |
| 5 | `Escape point:` line | Quality rule | Line visible in CAPA text fields |
| 6 | Attach: EIF (`wc_attach_file`) or Windchill job | Setting or development | Attached once |
| 7 | Approval | No change | — |
| 8 | Test changes | Test data | EIF picks them up |

---

## 4. Azure / APIM tasks

| # | Task | Done when |
|---|---|---|
| 1 | Publish the MCP server at `/wc-mcp` (for example `https://customer-nexus.azure-api.net/wc-mcp/mcp`) | EIF hosts reach it |
| 2 | IP allow list for the EIF hosts | Other hosts get 403 |
| 3 | Subscription key for EIF, handed over through a secure channel. The `/wc-mcp` API reads it from the **`api-key`** header | Key set as `WINDCHILL_MCP_APIM_KEY` on the EIF host, and `WINDCHILL_MCP_APIM_HEADER=api-key` |
| 4 | Rate limit, request size and timeout policies | Windchill VM protected |

---

## 5. EIF tasks

### 5.1 Settings (`.env.local`)

| Variable | Notes |
|---|---|
| `WINDCHILL_MCP_ENABLED` | `true` to run the poller; `false` switches the integration off |
| `WINDCHILL_MCP_URL` | the APIM endpoint |
| `WINDCHILL_MCP_AUTH` | `service-token` (default): EIF sends `WINDCHILL_MCP_SERVICE_TOKEN`. `mcp-managed`: the MCP server authenticates itself; needs `WINDCHILL_MCP_AUTH_ACKNOWLEDGED=true` |
| `WINDCHILL_MCP_POLL_SECONDS` | default 120, minimum 10 |
| `WINDCHILL_MCP_DISCOVER` | default `true` |
| `WINDCHILL_MCP_DISCOVER_SINCE` | optional first-run start, UTC `YYYY-MM-DDTHH:MM:SSZ`; default 7 days back |
| `WINDCHILL_MCP_STATE_FILE` | default `data/windchill/poller-state.json` |
| `WINDCHILL_MCP_CHANGE_NUMBERS_FILE` | optional extra list, one change number per line |
| `WINDCHILL_MCP_APIM_HEADER` | header carrying the APIM key; default `Ocp-Apim-Subscription-Key`, customer APIM uses `api-key` |
| `WINDCHILL_OUTBOX_DIR` | outbox folder for the outcome files (shared with Windchill in option 2) |
| `WINDCHILL_ATTACH_ENABLED` | `false` (default): EIF only reads. `true`: EIF attaches the files with `wc_attach_file`; needs `WINDCHILL_OUTBOX_DIR` |
| `WINDCHILL_ATTACH_OBJECT_TYPE` | `CR` (default), `CN`, `PR`, `CAPA` or `NC` |
| `WINDCHILL_BOM_ENABLED` | `false` (default). `true`: add affected parts and their whole BOM (all levels: down in one GetPartStructure call, up in batches) to each change event, for the graph (section 2.1) |
| `WINDCHILL_LOOKUP_TIMEOUT` | default 60 (up to 300): longest wait in seconds for a live part or BOM question (section 2.1b) |
| `EIF_PLM_SOURCE_ID` | the PLM source name from 5.3 |
| `EIF_PLM_SOURCE_OWNER` | identity behind `SPEED_EVENT_TOKEN` |
| `EIF_PLM_DATA_BASE` | default `http://127.0.0.1:8019`; plain HTTP to a private address needs `ALLOW_INSECURE_INTERNAL_HTTP=true` |
| `EIF_AGENTIC_BASE` | default `http://127.0.0.1:8012` |
| `EIF_PLM_PROCESSING_JOB` | default `semantic-source-validation:1.1.0` |
| `EIF_PLM_DECISION_QUESTION` | optional |

### 5.2 Secrets (environment variables on the EIF host, never in a file)

| Secret | From | Used for |
|---|---|---|
| `WINDCHILL_MCP_APIM_KEY` | Azure team | APIM key, sent in the `WINDCHILL_MCP_APIM_HEADER` header (only if APIM needs it) |
| `WINDCHILL_MCP_SERVICE_TOKEN` | Windchill / MCP team | `Authorization: Bearer` in `service-token` mode |
| `SPEED_EVENT_TOKEN` | EIF administrator | Post and prepare PLM events |
| `GRAPH_READ_TOKEN` | EIF administrator | Read the investigation, start and read the decision. Without it the poller stops at `awaiting_approval` |
| `SPEED_PATH_APPROVAL_TOKEN` | EIF administrator | Source registration only |

### 5.3 Register the PLM source (once per environment)

The source ID is chosen by the EIF administrator: lowercase, 3–63 characters, starts with a letter, letters, digits and dashes, for example `windchill-prod`. It must equal `EIF_PLM_SOURCE_ID`.

```powershell
backend\.dt_venv\Scripts\python.exe -m backend.windchill_mcp.setup_source --owner "<identity behind SPEED_EVENT_TOKEN>" --source-id windchill-prod
```

It needs `SPEED_PATH_APPROVAL_TOKEN`, `GRAPH_READ_TOKEN` and `EIF_PLM_DATA_BASE` in the same window. It is safe to rerun; a source owned by someone else is refused.

### 5.4 Start

Run **Install/update/repair**, then **Start** in Setup-EIF. To run one cycle by hand:

```powershell
backend\.dt_venv\Scripts\python.exe -m backend.windchill_mcp.poller --once
```

Exit code 2 means a missing credential or invalid settings. Logs: `logs/windows-services/windchill-poller.err.log`.

---

## 6. Outcome files (contract `eif-windchill-outcome-v1`)

For each completed decision the poller writes, atomically:

| File | Content |
|---|---|
| `<change>-<iteration>.json` | The outcome (below) |
| `<change>-<iteration>.json.sha256` | SHA-256 of the JSON |
| `<change>-<iteration>.pdf` | Readable report of the same content, printing the same SHA-256 |
| `<change>-<iteration>-r2.json`, `.sha256`, `.pdf` | The decision was redone for the same iteration with a different result: next revision (`-r3` and so on). The highest revision is current; earlier files stay |

JSON fields:

| Field | Content |
|---|---|
| `contract` | `eif-windchill-outcome-v1` |
| `windchill.change_number`, `.object_id`, `.iteration` | The Windchill change the outcome belongs to |
| `eif.change_request_number`, `.change_order_number`, `.case_id`, `.decision_run_id`, `.completed_at` | EIF references |
| `decision.disposition`, `.summary`, `.rationale`, `.next_action`, `.recommendation` | The EIF decision |
| `options[].coverage` | What was checked per option. `verified`, `requires_verification`, `incomplete`: evidence for the occurrence cause and escape point. `requirements_met`, `requirements_not_met`: the linked investigation's requirement checks only |
| `evidence` | Source references used |
| `approvals` | EIF Change Control actions (accept, authorize, execute): who and when |
| `advisory_only` | always `true` |

---

## 7. Technical queries to check each input

All are read only. **A** is a WRS URL to open in a browser as `svc_eif_reader`; **B** is the MCP `tools/call` body EIF sends (send it as in 7.7).

### 7.1 Service account works

A: `https://<host>/Windchill/servlet/odata/ChangeMgmt/ChangeRequests?$top=5&$select=Number,Name,State,LastModified`

B:
```json
{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"wc_query","arguments":{"domain":"ChangeMgmt","entity_set":"ChangeRequests","select":"Number,Name,State,LastModified","top":5}}}
```
Expect up to 5 changes. 401/403 or an empty list means account or ACL problems.

### 7.2 Discovery (what the poller runs each cycle)

A: `https://<host>/Windchill/servlet/odata/ChangeMgmt/ChangeRequests?$filter=LastModified gt 2026-12-01T00:00:00Z&$select=Number,LastModified&$orderby=LastModified asc&$top=50`

B:
```json
{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"wc_query","arguments":{"domain":"ChangeMgmt","entity_set":"ChangeRequests","filter":"LastModified gt 2026-12-01T00:00:00Z","select":"Number,LastModified","orderby":"LastModified asc","top":50}}}
```
Expect a change you just edited, with today's `LastModified`.

### 7.3 One change with affected objects and `EIF_SOURCE_ID`

A: `https://<host>/Windchill/servlet/odata/ChangeMgmt/ChangeRequests?$filter=Number eq '<number>'&$expand=AffectedObjects`

B:
```json
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"wc_query","arguments":{"domain":"ChangeMgmt","entity_set":"ChangeRequests","filter":"Number eq '<number>'","expand":"AffectedObjects"}}}
```

| Field | Needed for |
|---|---|
| `ID` | Change OID; the attach job's lookup |
| `Number`, `Name`, `State` | Change identity and state |
| `Iteration` / `Revision` / `VersionID` | Event revision and file name |
| `LastModified` | Discovery |
| `EIF_SOURCE_ID` | Evidence. Missing means "needs evidence" |
| `AffectedObjects[]` (`ID`, `Number`) | Empty means the change is skipped |

### 7.4 Affected objects only

A: `https://<host>/Windchill/servlet/odata/ChangeMgmt/ChangeRequests('<OID>')/AffectedObjects`

### 7.5 CAPAs with affected objects (escape-point source)

A: `https://<host>/Windchill/servlet/odata/CAPA/CAPAs?$expand=AffectedObjects&$orderby=LastModified desc&$top=200`

B:
```json
{"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"wc_query","arguments":{"domain":"CAPA","entity_set":"CAPAs","expand":"AffectedObjects","orderby":"LastModified desc","top":200}}}
```
Expect `Description`, `RequestAdditionalInformation`, `ReviewAdditionalInformation` with an `Escape point:` line, affected part numbers, and today's `LastModified` after quality saves. If `LastModified` did not change, the edit was made on another server or record type.

### 7.6 One CAPA by number

A: `https://<host>/Windchill/servlet/odata/CAPA/CAPAs?$filter=Number eq '<capa-number>'&$expand=AffectedObjects,PrimarySite,AdditionalSites,PrimaryRelatedPersonOrLocation`

B:
```json
{"jsonrpc":"2.0","id":6,"method":"tools/call","params":{"name":"wc_query","arguments":{"domain":"CAPA","entity_set":"CAPAs","filter":"Number eq '<capa-number>'","expand":"AffectedObjects,PrimarySite,AdditionalSites,PrimaryRelatedPersonOrLocation"}}}
```
Expect the `Escape point:` line and at least one affected part also on the change.

### 7.7 MCP connection through APIM (EIF administrator)

Secrets come from environment variables; never type them into a command or file.

```powershell
$h = @{ "api-key" = $env:WINDCHILL_MCP_APIM_KEY; "Accept" = "application/json, text/event-stream"; "MCP-Protocol-Version" = "2025-11-25" }
```

```powershell
$r = Invoke-WebRequest -Method Post -Uri $env:WINDCHILL_MCP_URL -Headers $h -ContentType "application/json" -Body '{"jsonrpc":"2.0","id":0,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"eif-check","version":"1"}}}'; $h["Mcp-Session-Id"] = $r.Headers["Mcp-Session-Id"]
```

```powershell
Invoke-WebRequest -Method Post -Uri $env:WINDCHILL_MCP_URL -Headers $h -ContentType "application/json" -Body '{"jsonrpc":"2.0","method":"notifications/initialized"}' | Out-Null
```

```powershell
(Invoke-WebRequest -Method Post -Uri $env:WINDCHILL_MCP_URL -Headers $h -ContentType "application/json" -Body '{"jsonrpc":"2.0","id":1,"method":"tools/list"}').Content
```

In `service-token` mode also add `"Authorization" = "Bearer $env:WINDCHILL_MCP_SERVICE_TOKEN"` to `$h`. Expect `wc_query` (and `wc_attach_file` for option 1) in the list. Send any body from 7.1–7.6 the same way.

### 7.7a Part with its BOM links (BOM load)

A (down): `https://<host>/Windchill/servlet/odata/ProdMgmt/Parts?$filter=Number eq 'ASM-ROT-1500' and View eq 'Design'&$expand=Uses($expand=Uses)`

A (where used): `https://<host>/Windchill/servlet/odata/ProdMgmt/Parts?$filter=Number eq 'SHAFT-1500' and View eq 'Design'&$expand=UsedBy`

B:
```json
{"jsonrpc":"2.0","id":7,"method":"tools/call","params":{"name":"wc_query","arguments":{"domain":"ProdMgmt","entity_set":"Parts","filter":"Number eq 'SHAFT-1500' and View eq 'Design'","expand":"UsedBy"}}}
```
Expect the child parts with quantity and line number (down), or the parent parts (up).

### 7.8 Metadata and attachments

- `https://<host>/Windchill/servlet/odata/ChangeMgmt/$metadata`: look for `EIF_SOURCE_ID`.
- `https://<host>/Windchill/servlet/odata/CAPA/$metadata`: look for `RequestAdditionalInformation`.
- `https://<host>/Windchill/servlet/odata/ChangeMgmt/ChangeRequests('<OID>')/Attachments`: after the attach job, one `.json` and one `.pdf` (the navigation name can differ by WRS version; check `$metadata`).

### 7.9 Checksum (the attach job must get the same value)

```powershell
(Get-FileHash "\\fileserver\eif-outbox\<change>-<iteration>.json" -Algorithm SHA256).Hash.ToLower(); Get-Content "\\fileserver\eif-outbox\<change>-<iteration>.json.sha256"
```

### 7.10 Results to send to EIF

| Check | Send back |
|---|---|
| 7.1 | Pass/fail and HTTP status |
| 7.2 | Whether an edited change appeared |
| 7.3 | JSON for one test change (field names kept; sensitive values removed) |
| 7.5 / 7.6 | CAPA number, `LastModified`, whether the `Escape point:` line is present |
| 7.7 | Tool list |
| 7.8 | Whether `EIF_SOURCE_ID` is in metadata |

Never paste tokens or keys into results or emails.

---

## 8. Check the whole flow

Do the steps in order; fix a failure before moving on.

| # | Step | Who | Expected |
|---|---|---|---|
| 1 | Call `/wc-mcp` from a host not on the allow list | Azure team | 403 |
| 2 | Queries 7.1, 7.3, 7.5 | Windchill admin | Data returned |
| 3 | 7.7 from the EIF host | EIF admin | `wc_query` listed |
| 4 | Edit a test change (with affected objects and `EIF_SOURCE_ID`) | Windchill user | Within one poll it shows in EIF Change Control |
| 5 | Approve it in Change Control (accept, authorize, run, verify) | EIF reviewer | Decision starts on the next poll |
| 6 | Wait for the decision | — | `.json`, `.json.sha256`, `.pdf` in the outbox |
| 7 | Option 1: next poll. Option 2: run the attach job twice | EIF / Windchill admin | Both files on the change, once; stage `attached` (option 1) |

---

## 9. Troubleshooting

| What you see | Likely cause | What to do |
|---|---|---|
| 403 from APIM | EIF host not on the allow list | Azure team adds it |
| 401 from APIM or Windchill | Wrong or expired key or token | Check `WINDCHILL_MCP_APIM_KEY` / `WINDCHILL_MCP_SERVICE_TOKEN` |
| Poller exits with code 2 | Missing credential or invalid setting | Read `windchill-poller.err.log` |
| Change never appears in EIF | No affected objects, outside the account's contexts, or older than the checkpoint | Add affected objects, grant read, or edit the change |
| 404 on the event step | PLM source not approved, disabled or owned by another account | Rerun `setup_source` as the owner |
| Stage stays `awaiting_approval` | Not yet approved in Change Control, or no `GRAPH_READ_TOKEN` | Approve; set the token |
| Outcome "needs evidence" | No `EIF_SOURCE_ID`, or no `Escape point:` line on a CAPA sharing a part | Fill in and save (the change or the CAPA); the next poll records a new event, which needs approval in Change Control again |
| No files in the outbox | `WINDCHILL_OUTBOX_DIR` unset or not writable, or decision not complete | Set the folder and check permissions |
| Stage stays `outcome_written` with attach on | `wc_attach_file` refused or not published, or no Modify Content right | Read `windchill-poller.err.log`; check the tool list and ACL |
| No PDF, only JSON | PDF library missing on the EIF host | Run Install/update/repair |
| Attach job moves a file to `stale\` | Change iteration moved on | Expected; wait for the new outcome |
| Attach job moves a file to `rejected\` | Checksum mismatch (partial copy or edited file) | Do not attach; tell the EIF admin |

---

## 10. Known limits

- The CAPA Investigation tab and Summary are not exposed by the Windchill API; the escape point must be in a CAPA text field.
- Option 2's attach job is built and run by the customer; EIF does not test it.
- `wc_attach_file` was taken from the customer's script and is tested only against a stand-in MCP server, not yet live.
- The person's on-behalf-of token is not used; the poller runs in `service-token` or `mcp-managed` mode.
- The MCP server also publishes other write tools (`wc_write_entity`, `wc_invoke_action` and others). EIF does not call them. `wc_attach_file` is called only when `WINDCHILL_ATTACH_ENABLED=true`.
- A PLM with an OSLC provider instead of MCP can use EIF's OSLC client (`OSLC_REMOTE_BASE_URL`); that path is not used for Windchill.
