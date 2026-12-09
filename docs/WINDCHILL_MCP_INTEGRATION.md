# Windchill integration runbook

**Status (2026-12-09):** implemented and run against a live Windchill server. EIF **reads** from Windchill through the Windchill MCP server and **writes nothing** to Windchill. EIF publishes its outcome as a JSON file and a PDF in an outbox folder; a Windchill job attaches them to the same change.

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

1. **Discover.** Reads change requests with `LastModified` after the last checkpoint. The first run looks back `WINDCHILL_MCP_DISCOVER_SINCE`, or 7 days.
2. **Read.** Reads each change with its affected objects. A change with no affected objects is skipped and logged until it is edited.
3. **Evidence.** If the change has `EIF_SOURCE_ID`, reads that EIF investigation (`GET /api/v1/change-intelligence/investigations/{id}`). Reads CAPAs and takes an `Escape point:` line from any CAPA that shares an affected part number with the change (recorded as `WC-CAPA-<number>`). Builds a CEIM decision projection (`backend/windchill_mcp/decision_projection.py`).
4. **Record.** Posts the change as a PLM event (`POST /api/v1/pipeline/speed/plm/sources/{source_id}/events`). The event id carries the change iteration and a digest of the evidence, so new evidence makes a new event.
5. **Prepare.** `POST .../events/{tracking_id}/prepare` with `EIF_PLM_PROCESSING_JOB` (default `semantic-source-validation:1.1.0`). EIF opens a change request in **Change Control**.
6. **Approve (people).** Reviewers accept, authorize, run and verify it in Change Control. The poller never approves.
7. **Decide.** The poller starts the decision (`POST /api/v1/plm-events/{tracking_id}/decision`). Before approval EIF answers 404 and the poller retries next cycle.
8. **Publish.** When the decision completes and `WINDCHILL_OUTBOX_DIR` is set, the poller writes the outcome files (section 6).

A recommendation needs both findings: **occurrence cause** (from the EIF investigation) and **escape point** (from the investigation or a CAPA line). Without both, the outcome is **"needs evidence"**.

Progress is kept in `WINDCHILL_MCP_STATE_FILE` (default `data/windchill/poller-state.json`): the checkpoint and each change's stage (`recorded`, `awaiting_approval`, `needs_review`, `decision_started`, `outcome_written`).

### What EIF reads from a change

| Event field | From the change |
|---|---|
| `change_id` | `Number` (with evidence: `urn:windchill:change:<Number>`) |
| `event_id` | `Number`-iteration (plus `-e<digest>` with evidence) |
| `object_id` | `ID` (change OID) |
| `revision` | `Iteration`, else `Revision`, else `v` + the number at the end of `VersionID` |
| `records` | number, name, state, affected object IDs (up to 200), one CEIM `ChangeRequest` record (mapping pack `data/ceim/mapping-packs/windchill.json`) |
| `issue_id` | `EIF_SOURCE_ID`, else the change number |

---

## 3. Windchill tasks

Menu names are from Windchill 12 and 13 and may differ slightly in other versions.

### Task 1. Read-only service account

1. **Site → Utilities → Participant Administration**: create a service user, for example `svc_eif_reader`, and a group `EIF Readers` containing it.
2. Add the group to the product, library and quality contexts EIF may see (context → **Team** → **Add Members**, reader role).
3. **Site → Utilities → Policy Administration**, domain of those contexts: grant **Read** and **Download** to `EIF Readers` on Change Request (`wt.change2.WTChangeRequest2`), Part (`wt.part.WTPart`), operation / process-plan objects if MPMLink is used, and CAPA.
4. Grant no Modify, Create, Delete, Set State or Revise.

Done when: the account opens a change, its Affected Objects and a CAPA, and cannot edit anything.

### Task 2. REST services and MCP server

1. Windchill REST Services (WRS) enabled, with the `ChangeMgmt` and `CAPA` domains.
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

### Task 6. Attach job (the only build in Windchill)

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
| 6 | Attach job, `svc_eif_attach` | Development | Attached once; stale skipped |
| 7 | Approval | No change | — |
| 8 | Test changes | Test data | EIF picks them up |

---

## 4. Azure / APIM tasks

| # | Task | Done when |
|---|---|---|
| 1 | Publish the MCP server at `/wc-mcp` (for example `https://azdtapimanager.azure-api.net/wc-mcp/mcp`) | EIF hosts reach it |
| 2 | IP allow list for the EIF hosts | Other hosts get 403 |
| 3 | Subscription key for EIF, handed over through a secure channel | Key set as `WINDCHILL_MCP_APIM_KEY` on the EIF host |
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
| `WINDCHILL_OUTBOX_DIR` | the shared outbox folder the attach job reads |
| `EIF_PLM_SOURCE_ID` | the PLM source name from 5.3 |
| `EIF_PLM_SOURCE_OWNER` | identity behind `SPEED_EVENT_TOKEN` |
| `EIF_PLM_DATA_BASE` | default `http://127.0.0.1:8019`; plain HTTP to a private address needs `ALLOW_INSECURE_INTERNAL_HTTP=true` |
| `EIF_AGENTIC_BASE` | default `http://127.0.0.1:8012` |
| `EIF_PLM_PROCESSING_JOB` | default `semantic-source-validation:1.1.0` |
| `EIF_PLM_DECISION_QUESTION` | optional |

### 5.2 Secrets (environment variables on the EIF host, never in a file)

| Secret | From | Used for |
|---|---|---|
| `WINDCHILL_MCP_APIM_KEY` | Azure team | `Ocp-Apim-Subscription-Key` header (only if APIM needs it) |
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

JSON fields:

| Field | Content |
|---|---|
| `contract` | `eif-windchill-outcome-v1` |
| `windchill.change_number`, `.object_id`, `.iteration` | The Windchill change the outcome belongs to |
| `eif.change_request_number`, `.change_order_number`, `.case_id`, `.decision_run_id`, `.completed_at` | EIF references |
| `decision.disposition`, `.summary`, `.rationale`, `.next_action`, `.recommendation` | The EIF decision |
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
$h = @{ "Authorization" = "Bearer $env:WINDCHILL_MCP_SERVICE_TOKEN"; "Ocp-Apim-Subscription-Key" = $env:WINDCHILL_MCP_APIM_KEY; "Accept" = "application/json, text/event-stream" }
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

Expect `wc_query` in the list. Send any body from 7.1–7.6 the same way.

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
| 7 | Run the attach job twice | Windchill admin | Both files on the change, once |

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
| Outcome "needs evidence" | No `EIF_SOURCE_ID`, or no `Escape point:` line on a CAPA sharing a part | Fill in and save; the next poll records a new event |
| No files in the outbox | `WINDCHILL_OUTBOX_DIR` unset or not writable, or decision not complete | Set the folder and check permissions |
| No PDF, only JSON | PDF library missing on the EIF host | Run Install/update/repair |
| Attach job moves a file to `stale\` | Change iteration moved on | Expected; wait for the new outcome |
| Attach job moves a file to `rejected\` | Checksum mismatch (partial copy or edited file) | Do not attach; tell the EIF admin |

---

## 10. Known limits

- The CAPA Investigation tab and Summary are not exposed by the Windchill API; the escape point must be in a CAPA text field.
- The attach job is built and run by the customer; EIF does not test it.
- The person's on-behalf-of token is not used; the poller runs in `service-token` or `mcp-managed` mode.
- The MCP server also publishes write tools (`wc_write_entity`, `wc_invoke_action` and others). EIF does not call them.
- A PLM with an OSLC provider instead of MCP can use EIF's OSLC client (`OSLC_REMOTE_BASE_URL`); that path is not used for Windchill.
