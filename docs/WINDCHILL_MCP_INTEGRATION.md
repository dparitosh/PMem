# Windchill MCP integration

**Status:** design. Items marked **Implemented** exist in this repository today. Items marked **Proposed** are part of the design and still to build; names may change when the Windchill MCP server's real tool list is known.

**Principle:** all PLM communication goes through the Windchill MCP API. The MCP server runs on the Windchill VM and is published through Azure API Management (APIM). EIF is always the caller of the MCP server. **EIF pulls change events** from Windchill through the MCP server (decided 2026-12-09, section 2.1).

```
EIF (agentic service, change poller, change control)
   │  HTTPS: MCP tools/call, OAuth token for the person, APIM key, trace headers
   ▼
Azure APIM  /wc-mcp   (validate-jwt, identity pass-through, quota, size and timeout limits)
   ▼
Windchill MCP server (Windchill VM)  ──►  Windchill REST services / vault
```

## Quick reference: what EIF configures, what Windchill configures, and which endpoints are used

Use this section to see who does what. The detail behind each row is in sections 0 to 8. Rows marked **[open]** were written before the pull design was chosen (section 2.1); read them as "EIF pulls".

### A. EIF side: settings (`.env.local`, set by the EIF administrator)

| Setting | Example | Purpose | Needed by |
|---|---|---|---|
| `WINDCHILL_MCP_ENABLED` | `true` | Turns the poller on | Poller |
| `WINDCHILL_MCP_URL` | `https://azdtapimanager.azure-api.net/wc-mcp/mcp` | MCP endpoint through APIM (value from the Azure team) | Poller |
| `WINDCHILL_MCP_AUTH` | `service-token` or `mcp-managed` | Who authenticates to Windchill: EIF (`service-token`) or the MCP server (`mcp-managed`) | Poller |
| `WINDCHILL_MCP_AUTH_ACKNOWLEDGED` | `true` | Required when `WINDCHILL_MCP_AUTH=mcp-managed`: confirms the MCP server enforces Windchill authentication | Poller |
| `WINDCHILL_MCP_CHANGE_NUMBERS_FILE` | `data/windchill/change_numbers.txt` | Change numbers to read, one per line. Used until a change-list tool is published | Poller |
| `WINDCHILL_MCP_POLL_SECONDS` | `120` | Interval between poll cycles | Poller |
| `EIF_PLM_SOURCE_ID` | `windchill-prod` | Name of the PLM source, chosen by the EIF administrator; appears in the event URL | Poller, sender |
| `EIF_PLM_SOURCE_OWNER` | `deployment-bootstrap` | Identity behind `SPEED_EVENT_TOKEN`; the source must be owned by it | Source setup |
| `EIF_PLM_DATA_BASE` | `http://127.0.0.1:8019` | Address of the Data Pipeline service | Poller, source setup |
| `ALLOW_INSECURE_INTERNAL_HTTP` | `false` | Allows plain HTTP to a private address. Needs customer security approval | Poller |
| `EIF_PLM_DECISION_QUESTION` | optional | Question sent with each change; a default is used if unset | Poller |

### B. EIF side: secrets (environment variables on the EIF host, never in a file)

| Secret | Who issues it | Where it is held | Used for |
|---|---|---|---|
| `SPEED_PATH_APPROVAL_TOKEN` | EIF administrator | Environment variable (used during source setup) | Create and approve the PLM source |
| `SPEED_EVENT_TOKEN` | EIF administrator | Environment variable; registered in the EIF credential store | Post, read and prepare PLM events |
| `GRAPH_READ_TOKEN` | EIF administrator | Environment variable; registered in the EIF credential store | Read decisions, evidence and sources |
| `WINDCHILL_MCP_APIM_KEY` | Azure / APIM team | Environment variable; optional, only if APIM requires it | `Ocp-Apim-Subscription-Key` header on every MCP call |
| `WINDCHILL_MCP_SERVICE_TOKEN` | Windchill / MCP team | Environment variable; `service-token` mode only | `Authorization: Bearer` header on every MCP call |

The local test setup currently keeps `SPEED_EVENT_TOKEN` and the other tokens in `.env.local`. That must change before any shared or customer deployment (see the 2026-12-08 audit).

### C. EIF side: endpoints

Ports are from the Windows start order: Data Pipeline 8019, Agentic 8012, OSLC service 8015. Paths start with `/api/v1` unless the row says otherwise.

| Service | Method and path | Key | Called by | Purpose |
|---|---|---|---|---|
| Data Pipeline 8019 | `POST /pipeline/speed/sources` | `SPEED_PATH_APPROVAL_TOKEN` | Source setup | Register a PLM source (draft, disabled) |
| Data Pipeline 8019 | `POST /pipeline/speed/sources/{source_id}/approve` | `SPEED_PATH_APPROVAL_TOKEN` | Source setup | Approve and enable the source |
| Data Pipeline 8019 | `POST /pipeline/speed/plm/sources/{source_id}/events` | `SPEED_EVENT_TOKEN` | Poller or sender **[open]** | Record one change; returns `tracking_id` |
| Data Pipeline 8019 | `GET /pipeline/speed/plm/sources/{source_id}/events/{tracking_id}` | `SPEED_EVENT_TOKEN` | Poller or sender **[open]** | Read the status of one recorded change |
| Data Pipeline 8019 | `POST /pipeline/speed/plm/sources/{source_id}/events/{tracking_id}/prepare` | `SPEED_EVENT_TOKEN` | Poller or sender **[open]** | Reconcile the event and propose a change request. Body: `job_id`, `version` |
| Data Pipeline 8019 | `POST /pipeline/speed/plm/sources/{source_id}/file-events` | `SPEED_EVENT_TOKEN` | Not used for Windchill | Event with a PLMXML file only |
| Agentic 8012 | `POST /plm-events/{tracking_id}/decision` | `GRAPH_READ_TOKEN` | EIF UI or poller | Start the decision run for a recorded change |
| Agentic 8012 | `GET /plm-events/{tracking_id}/decision` | `GRAPH_READ_TOKEN` | EIF UI | Read the decision result |
| Agentic 8012 | `GET /goals/{run_id}` | `GRAPH_READ_TOKEN` | EIF UI | Read a run's status |
| Agentic 8012 | `POST /plm-decisions/goals/{run_id}/rca-signoff` | EIF UI session | Engineer in EIF UI | Sign off the root-cause analysis |
| Agentic 8012 | `POST /plm-decisions/goals/{run_id}/correction-selection` | EIF UI session | Engineer in EIF UI | Select the correction. Refused until the root-cause analysis is signed off |
| Agentic 8012 | `GET /plm-decisions/goals/{run_id}/correction-handoff` | `CHANGE_CONTROL_READ_TOKEN` | Change Control | Read the correction for hand-off |
| OSLC 8015 | `POST /change-control/corrective-orders/{run_id}` | `DATA_JOB_APPROVAL_TOKEN` (reviewer) | Reviewer | Create the corrective order |
| OSLC 8015 | `POST /change-control/corrective-orders/{run_id}/provider-authorization` | `SPEED_EVENT_TOKEN` | EIF | Check the approval in Windchill through `get_approval` (not yet published on the MCP server) |
| OSLC 8015 | `GET /change-control/corrective-orders/{run_id}/outcome` | `GRAPH_READ_TOKEN` | EIF UI | Read the outcome |
| OSLC 8015 | `GET /api/v1/change-control/corrective-orders/{run_id}/provider-outcome` and the `/oslc/...` provider routes (the `/oslc` prefix has no `/api/v1`) | per route | Windchill side (OSLC option only, section 6) | Provider contract, if MCP is not used |

EIF also calls its own Data Pipeline endpoint `GET /pipeline/speed/plm/events/{tracking_id}/decision-evidence` (key `GRAPH_READ_TOKEN`) when it starts a decision. This is internal and is not called by Windchill.

### D. Windchill side: configuration (Windchill administrator)

EIF only reads from Windchill (decided 2026-12-09). Windchill attaches the EIF outcome files itself.

| Item | Where in Windchill | Needed by EIF |
|---|---|---|
| Service account with **read-only** access to change requests, their affected objects, CAPAs and parts. No write, edit or state-change rights | Participants, Policy Administration (ACLs) | Yes, for every MCP read |
| Windchill REST services on, OData domains `ChangeMgmt` (change requests) and the CAPA domain (`CAPAs`); `ProdMgmt`, `DocMgmt` optional | Windchill server | Yes; the MCP server calls them |
| MCP server on the Windchill VM, publishing `wc_query` | Windchill VM | Yes |
| Every change EIF should analyse has **affected objects**. A change without them is skipped until it is edited | Change request, Affected Objects tab | Yes |
| Editing a change updates `LastModified` (standard Windchill behaviour). EIF finds new and edited changes by it | Windchill server | Yes |
| Change carries the EIF case id in an attribute `EIF_SOURCE_ID` (for example `CHG-INV-031`) | Type and Attribute Management | Yes, for a recommendation; without it the outcome is "needs evidence" |
| Quality records the escape point on a CAPA that shares an affected part with the change: a line `Escape point: <text>` in Description, Request additional information or Review additional information | CAPA, Details | Yes, for a recommendation, unless the EIF investigation already holds it |
| A customer job that attaches `<change>-<iteration>.json` and `.pdf` from the EIF outbox folder to that change (see 0.1, item 6) | Windchill job or scheduled task | Yes, to see the outcome in Windchill |
| Approval stays inside the normal Windchill change workflow | Workflow template | Unchanged |
| Test context with two or three sample changes | Windchill test server | Yes, for the first test |

Windchill needs no EIF address and no EIF token. Windchill does not call EIF. The outcome attributes `EIF_OUTCOME_ID`, `EIF_OUTCOME_DIGEST`, `EIF_STATUS` and `EIF_KIND`, and the `record_outcome` and `get_approval` tools, are no longer needed.

### E. Windchill side: endpoints EIF calls

| Endpoint or tool | Protocol and auth | Used by EIF today? | Purpose |
|---|---|---|---|
| `https://azdtapimanager.azure-api.net/wc-mcp/mcp` | Streamable HTTP. `Authorization: Bearer` (`service-token` mode) and `Ocp-Apim-Subscription-Key` (if set) | Yes, the poller | MCP session: `initialize`, `notifications/initialized`, `tools/call` |
| Tool `wc_query` with `ChangeRequests` and `AffectedObjects` | MCP `tools/call` | Yes, the poller | Read one change request and its affected objects |
| Tool `wc_invoke_action` | MCP `tools/call` | No | Published by the server; not used by the poller |
| Tool `wf_get_n_level_bom` | MCP `tools/call` | No | Published by the server; not used by the poller |
| Tool `list_changes` | MCP | No, not published | Find changes since the last run. Needed to replace the change-numbers file |
| Tool `get_approval` | MCP | No, not published | Approval check before an outcome is recorded |
| Tool `record_outcome` | MCP | No, not published | Write the outcome to Windchill (with idempotency key and expected iteration) |
| Tool `get_documents`, `get_content_link` | MCP | No, not published | Documents and short-lived download links |
| `/Windchill/servlet/odata/ChangeMgmt/ChangeRequests` | Windchill REST, behind the MCP server | Not called by EIF | Windchill administrator's check that the service account can read changes |

### F. Azure / APIM: what the Azure team provides

| Item | Purpose |
|---|---|
| Route `/wc-mcp` to the Windchill MCP server | The only Windchill address EIF uses |
| Subscription key for EIF | Identifies EIF on every call |
| Token validation (`validate-jwt`) for `api://windchill-mcp` | Planned; not yet configured |
| IP allow list for EIF hosts | Only EIF hosts can call the route |

---

## 0. What the Windchill team does in their system

Windchill stays the system of record. EIF only reads from it. EIF writes its outcome as a JSON file and a PDF into an outbox folder, and a Windchill job attaches them to the same change. The Windchill team **installs nothing from EIF** and **configures no EIF URL, webhook or token** in Windchill.

### 0.1 Checklist for the Windchill administrator

| # | Task | Where | Done when |
|---|---|---|---|
| 1 | Create a **read-only service account** (or MCP-managed access) that can read change requests, affected objects, CAPAs and parts. No write rights anywhere | Participants, Policy Administration (ACLs) | The account opens a change and its affected parts, and cannot edit anything |
| 2 | Agree which change types and contexts EIF may see | Windchill contexts and ACLs | List agreed with EIF |
| 3 | Enable **REST services**: `ChangeMgmt` and the CAPA domain | Windchill server | `GET /Windchill/servlet/odata/ChangeMgmt/ChangeRequests` answers for the service account; CAPAs list too |
| 4 | Run the **MCP server** on the Windchill VM with `wc_query` | Windchill VM | Tool list includes `wc_query` |
| 5 | Add the attribute **`EIF_SOURCE_ID`** to the change request type and fill it with the EIF case id | Type and Attribute Management | `wc_query` returns `EIF_SOURCE_ID` on the change |
| 6 | Build the **attach job**: watch the EIF outbox folder (shared folder set by `WINDCHILL_OUTBOX_DIR`); for each `<change>-<iteration>.json`, check the `.json.sha256`, then attach the `.json` and `.pdf` to that change as secondary content. Only attach when the change iteration still matches; skip a file already attached | Windchill job / scheduled task, file share | A test outcome appears on the change; running the job twice attaches once |
| 7 | Tell quality how to record the **escape point**: on the CAPA that shares an affected part, add a line `Escape point: <text>` in Description, Request additional information or Review additional information, and save. The Investigation tab and Summary are not read by the API | CAPA | `wc_query` on CAPAs shows the line |
| 8 | Keep **approval in the Windchill workflow**; EIF's own approvals are in EIF Change Control and are listed in the outcome file | Workflow template | Unchanged |
| 9 | Give EIF a **test context** with 2–3 sample changes with affected parts | Windchill test server | EIF finds them on the next poll |
| 10 | Optional: expose the CAPA Investigation tab through the API | MCP server | Requested; not needed today |

### 0.2 Checklist for the Azure / network team

| # | Task | Done when |
|---|---|---|
| 1 | Publish the MCP server through APIM as `/wc-mcp` with the policies in section 1.4 | EIF hosts reach it; other hosts get 403 |
| 2 | Register an Entra app for the audience `api://windchill-mcp` and allow EIF's app on-behalf-of | Token for a test user is accepted by APIM |
| 3 | Issue an APIM subscription key for EIF and hand it to the EIF administrator (not by email in plain text) | Key stored in EIF Admin → Service credentials |

### 0.3 What the Windchill team hands to EIF

- MCP endpoint URL through APIM (or the OSLC base URL).
- OAuth audience and tenant, and the APIM subscription key (secure channel).
- The change types and contexts, confirmation that `EIF_SOURCE_ID` exists, and the outbox folder path the attach job reads.
- A test context with sample changes.

### 0.4 What Windchill users see day to day

- Changes are created, reviewed and approved in Windchill exactly as today.
- After EIF approval and the decision, the EIF outcome (JSON and a readable PDF with its SHA-256) appears as attachments on the change. It is advisory; the change board decides in Windchill as today.
- Nothing in Windchill depends on EIF being up. If EIF is down, Windchill works normally and EIF catches up on the next poll.

## 1. Where the Windchill MCP endpoint is configured in EIF

Configuration is per environment. Leaving `WINDCHILL_MCP_ENABLED` unset or false disables the integration without code changes.

### 1.1 Settings: `.env.local` (Proposed)

The variables the code reads today are listed in section 2.4 and in `config/deployment.env.example`. Rows marked *planned* are not read by the code yet. Only `WINDCHILL_MCP_ENABLED`, `WINDCHILL_MCP_URL` and `WINDCHILL_MCP_POLL_SECONDS` in this table are read by the poller today; the other rows are design only.

| Setting | Example | Purpose |
|---|---|---|
| `WINDCHILL_MCP_ENABLED` | `true` | Turns the integration on for this environment |
| `WINDCHILL_MCP_URL` | `https://azdtapimanager.azure-api.net/wc-mcp/mcp` | APIM-published MCP endpoint (streamable HTTP); read by the poller |
| `WINDCHILL_MCP_AUDIENCE` | `api://windchill-mcp` | OAuth audience/scope APIM validates (planned; not read) |
| `WINDCHILL_MCP_POLL_SECONDS` | `120` | How often EIF runs its change query (the detection delay); see section 2.3 for the gap in change polling |
| `WINDCHILL_MCP_CHANGE_TYPES` | `ProblemReport,ChangeRequest,ChangeNotice` | Change object types EIF watches (planned; not read) |
| `WINDCHILL_MCP_KIND_ATTRIBUTE` | `EIF_KIND` | Name of the marker attribute that tells a CAPA from a plain change request (proposed; not read) |
| `WINDCHILL_MCP_STATUS_ATTRIBUTE` | `EIF_STATUS` | Name of the field EIF writes to show the stage of the decision on the change (proposed; not read) |
| `WINDCHILL_MCP_TIMEOUT_SECONDS` | `60` | Per-call timeout; keep below the APIM timeout (planned; not read; the client uses 60 s by default) |
| `WINDCHILL_MCP_PAGE_SIZE` | `200` | Page size for BOM, where-used and change lists (planned; not read) |
| `WINDCHILL_MCP_MAX_RESPONSE_BYTES` | `8388608` | Largest accepted tool response; files use download links instead (planned; not read; the client default is 8 MiB) |

### 1.2 Secrets: EIF central credential store (Proposed profiles)

Secrets never go in `.env.local`, `catalog.json`, prompts or logs. The credential store (Admin → Service credentials, PostgreSQL table `eif_api_credentials`) keeps salted hashes only and never returns a key.

| Credential profile | Holds |
|---|---|
| `WINDCHILL_MCP_CLIENT_SECRET` | Entra app registration secret used to obtain tokens for the person (on-behalf-of). Planned: the on-behalf-of token is not built yet |

These profile names must be added to `PROFILES` in `backend/eif_platform/credentials.py`.

The store keeps only salted hashes and never returns a key. Values that EIF must send out, such as the APIM key used by the Windchill poller and the `SPEED_EVENT_TOKEN` it posts with, are therefore environment variables (section 2.4), not store profiles.

### 1.3 MCP server and tools: `backend/agentic_service/catalog.json`

**Implemented:** the `mcp_servers` and `tools` sections, MCP tool listing and calls (`backend/agentic_service/mcp_transport.py`), and catalog validation (`backend/agentic_service/catalog_contract.py`). `catalog.json` has no Windchill server or tool entry yet; the entries below are proposed.

**Limitation:** the transport accepts only `stdio` servers today. A remote Windchill MCP server needs a **streamable-HTTP transport** in `mcp_transport.py` (Proposed).

Proposed server entry. The URL comes from settings, and secrets come from the credential store:

Proposed server entry. The URL and the operation names come from the Windchill configuration supplied by the customer. The poller does not read this entry:

```json
{
  "id": "windchill",
  "transport": "streamable-http",
  "url": "https://azdtapimanager.azure-api.net/wc-mcp/mcp",
  "enabled_env": "WINDCHILL_MCP_ENABLED",
  "auth": {"type": "oauth-obo", "audience_env": "WINDCHILL_MCP_AUDIENCE", "client_secret_profile": "WINDCHILL_MCP_CLIENT_SECRET"},
  "headers_from_credentials": {"Ocp-Apim-Subscription-Key": "WINDCHILL_MCP_APIM_KEY"},
  "timeout_env": "WINDCHILL_MCP_TIMEOUT_SECONDS",
  "operations": ["plm.read", "plm.outcome"]
}
```

APIM requires the subscription key on every call. EIF sends it in the `Ocp-Apim-Subscription-Key` header. The poller reads it from the `WINDCHILL_MCP_APIM_KEY` **environment variable** (section 2.4); it is not a credential-store profile. Its value is never written in a file.

Proposed tool entries. Use one entry per Windchill MCP tool; `mutates` drives approval and agent restrictions:

```json
{"id": "windchill.wc_query", "transport": "mcp", "server_id": "windchill", "mutates": false}
{"id": "windchill.record_outcome", "transport": "mcp", "server_id": "windchill", "mutates": true}
```

### 1.4 Azure APIM (customer)

| Policy | Purpose |
|---|---|
| `validate-jwt` | Accept only tokens issued for `WINDCHILL_MCP_AUDIENCE` |
| Identity pass-through | Forward the person's identity so Windchill applies that person's access rights |
| Subscription key | Identifies EIF as the client |
| `rate-limit-by-key`, quota | Protects the Windchill VM |
| Request/response size and timeout limits | Large files use download links, not MCP responses |
| IP filter | Only EIF hosts may call the API |

### 1.5 Windchill VM (customer)

The MCP server service and its Windchill REST credentials are configured on the Windchill VM. **No EIF URL or token is stored in Windchill.**

## 2. EIF APIs and Windchill

### 2.1 EIF APIs shared with Windchill

**Decision (2026-12-09): EIF pulls.** The EIF change auto-pull (section 2.4) finds changed Windchill change requests through the MCP server and posts them to EIF's event endpoint. Nobody types change numbers, and Windchill needs no sender. A separate push sender is still possible (it needs its own `SPEED_EVENT_TOKEN` and the CEIM payload), but it is not the supported setup.

Windchill itself calls no EIF API, and EIF exposes no endpoint to Windchill. The event endpoint below is internal to the EIF network and must **not** be published to Windchill through APIM. The EIF APIs used by the flow are:

| EIF API (Implemented) | Earlier purpose | Now |
|---|---|---|
| `POST /api/v1/pipeline/speed/plm/sources/{source_id}/events` (Data Pipeline 8019) | A PR/CR event is posted to EIF | Called by the EIF change auto-pull (section 2.4) |
| `POST /api/v1/pipeline/speed/plm/sources/{source_id}/file-events` | Windchill pushes an event with a file | Not used; files arrive through `get_content_link` |
| `GET /api/v1/change-control/corrective-orders/{run_id}/provider-outcome` (OSLC service 8015) | Windchill pulls the outcome | Replaced by EIF calling `record_outcome` |
| `POST /api/v1/change-control/corrective-orders/{run_id}/provider-outcome/acknowledgment` | Windchill acknowledges the outcome | Replaced by the `record_outcome` result |

### 2.2 EIF APIs used inside the flow (Implemented, internal)

Called by EIF components or by people in the EIF UI. None of them is reachable from Windchill.

| Step | Service | Method and path | Caller |
|---|---|---|---|
| Record a detected change | Data Pipeline 8019 | `POST /api/v1/pipeline/speed/plm/sources/{source_id}/events` | EIF change poller, or a sender (open decision, section 2.1) |
| Prepare evidence | Data Pipeline 8019 | `POST /api/v1/pipeline/speed/plm/sources/{source_id}/events/{tracking_id}/prepare` | Poller / agent |
| Start the decision | Agentic 8012 | `POST /api/v1/plm-events/{tracking_id}/decision` | Poller |
| Read decision status | Agentic 8012 | `GET /api/v1/plm-events/{tracking_id}/decision` | EIF UI |
| Root-cause sign-off | Agentic 8012 | `POST /api/v1/plm-decisions/goals/{run_id}/rca-signoff` | Engineer in EIF UI |
| Correction selection | Agentic 8012 | `POST /api/v1/plm-decisions/goals/{run_id}/correction-selection` | Engineer in EIF UI |
| Correction hand-off | Agentic 8012 | `GET /api/v1/plm-decisions/goals/{run_id}/correction-handoff` | Change Control, with `CHANGE_CONTROL_READ_TOKEN`. The decision owner may also read it; other graph readers are refused |
| Corrective order | OSLC service 8015 | `POST /api/v1/change-control/corrective-orders/{run_id}` | EIF, with `Idempotency-Key` |
| Approval check | OSLC service 8015 | `POST /api/v1/change-control/corrective-orders/{run_id}/provider-authorization` | EIF; reads the Windchill approval through `get_approval` (Proposed) |
| Outcome | OSLC service 8015 | `GET /api/v1/change-control/corrective-orders/{run_id}/outcome` | EIF UI |

The Engineering investigation tab (Analyze investigation and its AI recommendation) reads the ontology and is not part of this event flow. It does not receive Windchill events and uses no source ID.

### 2.3 Windchill MCP tools EIF calls

Names such as `record_outcome`, `get_approval` and `get_content_link` elsewhere in this document are the planned capabilities; the table below states which ones the server publishes today.

The server at `WINDCHILL_MCP_URL` was reported to publish 14 tools. This was not re-checked in the 2026-12-08 audit; run `tools/list` against the live endpoint before relying on it. EIF uses only the read tools below. The payloads are the published examples and are built by `backend/windchill_mcp/contract.py`.

| Need | Tool | Payload (published example) | Returns |
|---|---|---|---|
| Change request with affected objects | `wc_query` | `{"domain": "ChangeMgmt", "entity_set": "ChangeRequests", "filter": "Number eq '00011'", "expand": "AffectedObjects"}` | the change request and its affected objects |
| CAPA with affected objects, sites and person or location | `wc_query` | `{"domain": "CAPA", "entity_set": "CAPAs", "filter": "Number eq '0000000001'", "expand": "AffectedObjects,PrimarySite,AdditionalSites,PrimaryRelatedPersonOrLocation"}` | the CAPA, objects, sites, related person |
| Multi-level BOM by part number | `wf_get_n_level_bom` | `{"view": "Design", "number": "HS-101000", "confirm": true}` | the part structure |
| Multi-level BOM by part OID | `wc_invoke_action` | `{"domain": "ProdMgmt", "path": "Parts('OR:wt.part.WTPart:310605')/PTC.ProdMgmt.GetPartStructure?$expand=Components($expand=Part($select=Name,Number),PartUse($select=ID,LineNumber,Quantity),Occurrence;$levels=max)", "confirm": true}` | the part structure |

Identifiers are validated before they are sent (`Number`: letters, digits, dots, dashes, underscores, up to 64; OID: `OR:<type>:<id>`), so an identifier cannot change the query.

**Not yet available on the server (gaps, to agree with the Windchill team before EIF uses them):**

| Needed for | Status |
|---|---|
| Change polling (`list_changes`): changes modified since the last run | No published tool. Needs a `wc_query` filter on the modified date; the field name must be confirmed with `wc_describe_domain` |
| Approval check (`get_approval`) | No published tool |
| Outcome write (`record_outcome`, with expected iteration and idempotency key) | No published tool. The server has write tools (`wc_write_entity`, `wf_release_part_when_ready`); EIF does not use them |
| Documents and download links (`get_documents`, `get_content_link`) | No published tool |

Transport: the endpoint is streamable HTTP. EIF's client (`backend/windchill_mcp/client.py`) sends `initialize`, then `notifications/initialized`, then `tools/call`, and reuses the `Mcp-Session-Id`. It takes the APIM subscription key and the bearer token from the caller; it does not store them.

### 2.4 Windchill change auto-pull (run against Windchill on 2026-12-09)

`backend/windchill_mcp/event_sync.py` reads each change with `wc_query` (ChangeRequests with AffectedObjects) and posts it to `POST /api/v1/pipeline/speed/plm/sources/{source_id}/events` (section 1 of [PLM_EVENT_DECISION_API.md](api/PLM_EVENT_DECISION_API.md)).

| Event field | From the change |
|---|---|
| `change_id` | `Number` |
| `event_id` | `Number`, `-`, iteration |
| `object_id` | `ID` (change OID) |
| `revision` | `Iteration` (or `Revision`) |
| `revision` fallback | when the change has no iteration or revision, `v` plus the number at the end of `VersionID` |
| `records` | number, name, state, affected object IDs (up to 200), and one CEIM `ChangeRequest` record (mapping pack `windchill.json`) |
| `issue_id` | `EIF_SOURCE_ID` when Windchill carries the EIF case id, else the change number |

Field names were confirmed by live read-only queries on 2026-12-09. A change with no affected objects is skipped and logged; it is picked up after it is edited in Windchill.

**What starts it.** `start-eif-services.ps1` (Setup-EIF **Start**, **Restart**, and the installer's start step) launches `python -m backend.windchill_mcp.poller` when `WINDCHILL_MCP_ENABLED=true`; **Stop** ends it. It is optional: if it cannot start, EIF keeps running and the start step prints a warning. Each cycle (`backend/windchill_mcp/poller.py`):

1. **Discover.** `wc_query` on `ChangeMgmt/ChangeRequests` with `LastModified gt <checkpoint>` (read only). The first run looks back `WINDCHILL_MCP_DISCOVER_SINCE`, or 7 days.
2. **Record.** Each change is read with its affected objects and posted as a PLM event.
3. **Prepare.** `POST .../events/{tracking_id}/prepare` with the approved workflow `EIF_PLM_PROCESSING_JOB` (default `semantic-source-validation:1.1.0`, the first version that accepts Windchill). EIF validates the change and opens an EIF change request.
4. **Approve (people).** The change request waits in **Change Control**. The poller never approves.
5. **Decide.** After approval and processing, the poller starts the agent decision (`POST /api/v1/plm-events/{tracking_id}/decision`, `GRAPH_READ_TOKEN`). Before approval EIF answers 404 and the poller tries again next cycle.

6. **Publish the outcome.** When the decision completes and `WINDCHILL_OUTBOX_DIR` is set, the poller writes `<change>-<iteration>.json` (contract `eif-windchill-outcome-v1`: Windchill change number, object ID and iteration; EIF CR/CO; disposition, recommendation, rationale, next action, evidence; EIF approvals; `advisory_only: true`), a `.json.sha256` checksum and a readable `.pdf` that prints the same SHA-256. A customer job attaches both files to that Windchill change. EIF calls no Windchill write tool (decided 2026-12-09); the general write tools the MCP server publishes are not used.

**Evidence for a recommendation.** When the change carries `EIF_SOURCE_ID`, the poller reads that EIF investigation (`GET /api/v1/change-intelligence/investigations/{id}`) and attaches a CEIM decision projection (`backend/windchill_mcp/decision_projection.py`). Occurrence-cause evidence comes from the investigation (`hasEvidence`). Escape-point evidence comes from the investigation (`hasEscapePointEvidence`) or from a Windchill CAPA that shares an affected part number with the change and has a line `Escape point: ...` in Description, Request additional information or Review additional information (recorded as `WC-CAPA-<number>`). The CAPA Investigation tab is not exposed by the Windchill API; exposing it is a request for the Windchill MCP team. Without both findings the decision holds at "needs evidence". The event id carries a digest of the projection, so new evidence produces a new event.

Progress is kept in `WINDCHILL_MCP_STATE_FILE` (default `data/windchill/poller-state.json`): the checkpoint and each change's stage (`recorded`, `awaiting_approval`, `decision_started`, `needs_review`). Nothing is written to Windchill.

Settings:

| Variable | Notes |
|---|---|
| `WINDCHILL_MCP_ENABLED` | must be `true` |
| `WINDCHILL_MCP_URL` | the APIM endpoint |
| `WINDCHILL_MCP_APIM_KEY` | APIM subscription key. Environment variable only, set in the host environment and not in a file. The credential store keeps only hashes, so it cannot supply this value. Optional: sent only when set |
| `WINDCHILL_MCP_AUTH` | `service-token` (default) or `mcp-managed`. `service-token`: EIF sends `WINDCHILL_MCP_SERVICE_TOKEN` as a Bearer token. `mcp-managed`: the MCP server authenticates to Windchill itself and EIF sends no Windchill credential. Any other value is refused |
| `WINDCHILL_MCP_AUTH_ACKNOWLEDGED` | Must be exactly `true` when `WINDCHILL_MCP_AUTH=mcp-managed`. It confirms the MCP server enforces Windchill authentication; without it the poller refuses to start |
| `WINDCHILL_MCP_SERVICE_TOKEN` | Windchill service credential for `service-token` mode. Environment variable only |
| `WINDCHILL_MCP_DISCOVER` | default `true`. `false` turns discovery off (only the numbers file is read) |
| `WINDCHILL_MCP_DISCOVER_SINCE` | optional first-run start, UTC `YYYY-MM-DDTHH:MM:SSZ`; default 7 days back |
| `WINDCHILL_MCP_STATE_FILE` | default `data/windchill/poller-state.json` |
| `EIF_PLM_PROCESSING_JOB` | default `semantic-source-validation:1.1.0` |
| `EIF_AGENTIC_BASE` | default `http://127.0.0.1:8012` |
| `GRAPH_READ_TOKEN` | starts the decision. Without it the poller stops at `awaiting_approval` |
| `WINDCHILL_OUTBOX_DIR` | optional; folder for the outcome JSON, checksum and PDF that Windchill attaches |
| `WINDCHILL_MCP_CHANGE_NUMBERS_FILE` | optional extra list, one change number per line; `#` starts a comment |
| `WINDCHILL_MCP_POLL_SECONDS` | default 120, minimum 10 |
| `EIF_PLM_DATA_BASE` | default `http://127.0.0.1:8019`. A private address over plain HTTP needs `ALLOW_INSECURE_INTERNAL_HTTP=true`; loopback does not |
| `EIF_PLM_SOURCE_ID` | the source ID chosen when the source is registered (section 8.3); the source must be approved and owned by the token holder |
| `SPEED_EVENT_TOKEN` | the event token for that source. Environment variable only, for the same reason as the APIM key |
| `EIF_PLM_DECISION_QUESTION` | optional; default is a generic permanent-correction question |

The poller runs in one of two modes (`WINDCHILL_MCP_AUTH`, above). In `service-token` mode it sends the service credential. In `mcp-managed` mode it sends no Windchill credential and relies on the MCP server. The person's on-behalf-of token (section 3) is not implemented and is not used by either mode. `WINDCHILL_MCP_BEARER_TOKEN` is not read.

```powershell
backend\.dt_venv\Scripts\python.exe -m backend.windchill_mcp.poller --once
```

Drop `--once` to keep it running. It exits with code 2 if no credential is configured for the chosen mode, or if the settings are invalid.

**Register the source once per environment.** `backend/windchill_mcp/setup_source.py` creates the source, approves it, and checks the result. It needs three values in the environment:

- `SPEED_PATH_APPROVAL_TOKEN` creates and approves the source.
- `GRAPH_READ_TOKEN` runs the final listing check. The server rejects the approval token on that call.
- `EIF_PLM_DATA_BASE` is the address where the Data Pipeline answers. It defaults to `http://127.0.0.1:8019`, which fails if the service listens only on the LAN address.

`--owner` must be the identity behind `SPEED_EVENT_TOKEN` (or set `EIF_PLM_SOURCE_OWNER`). `--source-id` sets the name (default `windchill-changes`). Its output names the value for `EIF_PLM_SOURCE_ID`. Section 8.3 explains how the source ID is chosen.

```powershell
backend\.dt_venv\Scripts\python.exe -m backend.windchill_mcp.setup_source --owner "<identity behind SPEED_EVENT_TOKEN>" --source-id windchill-prod
```

It is safe to run again. An existing source is approved again and checked; a source with a different owner is refused. Changes that come back `accepted`, `idempotent` or `conflict` are not sent again by the same process. A restart resends them, and EIF answers `conflict` because `occurred_at` is the poll time, which differs each run. This is reported and harmless. Stable timestamps need the change's own modified date (see the gaps in section 2.3).

## 3. What every EIF call to the Windchill MCP API carries

- Design: `Authorization: Bearer <token for the person>`, obtained on behalf of the user who started the agent run, plus the APIM subscription key. **Not implemented.** The poller sends the service credential (`service-token`) or none (`mcp-managed`), as section 2.4 describes.
- `X-Request-ID` and `traceparent`, so one ID follows the call through APIM, the MCP server and the Windchill logs; also `X-EIF-Initiator` and `X-EIF-Agent-Run`.
- `Idempotency-Key` on `record_outcome`.
- EIF rate limit per agent run and a circuit breaker per peer. Both are implemented in `backend/eif_platform/rate_limits.py`.

### 3.1 Payload the agent receives (Proposed)

The agent never talks to Windchill directly. EIF calls the MCP tool, checks the result, and gives the agent only the part it needs as a tool result. The agent sees the Windchill data, never the token, the APIM key or the trace headers.

Rules:

- The tool result is JSON, bounded by `WINDCHILL_MCP_MAX_RESPONSE_BYTES`. Lists are paged; the result carries `next_cursor` and `truncated`.
- Files are not inlined. A `get_content_link` result gives a short-lived link and a SHA-256, and EIF fetches the file.
- Every value keeps its source (change number, iteration) so the agent can cite it.
- The agent may propose; only `record_outcome` writes, and only after a person approves in Windchill (section 4).

Example: the tool result the agent receives for the change request query (`wc_query`, ChangeRequests with AffectedObjects), shown in the form EIF passes on (illustrative values; the field names above are planned, not yet checked against the server):

```json
{
  "tool": "windchill.wc_query",
  "source": {"system": "Windchill", "server": "windchill", "call_id": "req-7f3a"},
  "result": {
    "id": "OR:wt.change2.WTChangeRequest2:123456",
    "number": "CR-0042",
    "type": "ChangeRequest",
    "name": "Replace bearing seat on IM-1500",
    "state": "UNDER_REVIEW",
    "iteration": "A.2",
    "links": {"affected_objects": "…/get_affected_objects?change=CR-0042"}
  },
  "truncated": false
}
```

The EIF poller and the agent use the same shape. An error from Windchill or APIM is returned as a tool error with its status (for example 401 or 403), not as a result.

### 3.2 How EIF tells a PR, a CAPA and a change (Proposed)

EIF classifies each change from two fields that the change query returns:

1. **Windchill type** (`type`): `ProblemReport` is a PR; `ChangeRequest` and `ChangeNotice` are changes.
2. **Marker attribute** (named by `WINDCHILL_MCP_KIND_ATTRIBUTE`, default `EIF_KIND`): when it is set to `CAPA`, the change is a CAPA, whatever its Windchill type.

| Windchill type | `EIF_KIND` | EIF kind |
| --- | --- | --- |
| `ProblemReport` | any | PR |
| `ChangeRequest` or `ChangeNotice` | `CAPA` | CAPA |
| `ChangeRequest` or `ChangeNotice` | not set or other | Change |

The attribute is a soft attribute (IBA) on the change, set by the Windchill administrator (section 0.1, step 5). EIF only reads it; it never writes it. A change whose attribute is missing is classified as a plain change and shown with a warning, so a missing marker is visible instead of silently wrong.

### 3.3 How Windchill knows the EIF decision is complete (Superseded)

> Superseded on 2026-12-09: EIF writes nothing to Windchill. The outcome files attached by the Windchill job (section 0.1, item 6) show that the decision is complete. The design below is kept for reference only.

Windchill never calls EIF, so EIF tells Windchill through the change itself. EIF writes one status field, `EIF_STATUS`, through `record_outcome`, so the stage is visible in Windchill without leaving it.

| Stage in EIF | `EIF_STATUS` value written | Set by |
| --- | --- | --- |
| Decision run finished; corrective order prepared | `Decision complete, awaiting approval` | EIF, through `record_outcome` |
| Person approved in the Windchill workflow; EIF checked it with `get_approval` | `Approved, outcome being recorded` | EIF |
| `record_outcome` receipt received | `Outcome recorded` | EIF |
| Run blocked or failed | `EIF analysis blocked: <short reason>` | EIF |

Rules:

- Each write carries the change iteration it was based on. If the iteration has changed, the write is refused and EIF reads the change again (section 4, "Data changing mid-run").
- The status field is written only by EIF. Windchill users read it and do not edit it.
- Windchill can see the stage at any time. It is not a notification: nobody is alerted unless the Windchill workflow is set up to watch the field.
- This needs `record_outcome` to accept a status update as well as the outcome receipt. The Windchill team must agree to that contract change before it is built.

Setup step 5b in section 8 adds `EIF_STATUS` next to `EIF_OUTCOME_ID` and `EIF_OUTCOME_DIGEST`.

## 4. Known challenges and design answers

| Challenge | Design answer |
|---|---|
| What the MCP server exposes | Agree the tool contract in 2.3 before build |
| Permissions | Identity pass-through in APIM; agent runs act within the person's scope |
| Large files | `get_content_link` plus streaming into the SHA-256 artifact store |
| Data changing mid-run | Record the iteration or ETag; re-check before `record_outcome` |
| Large results | Paged tools and timeouts inside APIM limits |
| Writes | `record_outcome` de-duplicates on the idempotency key; writes only after human approval, inside the Windchill workflow |
| No push from MCP | EIF polls `list_changes` (no such tool is published yet, section 2.3); MCP subscriptions if the server supports them. Sender-push is the other open design (section 2.1) |

## 5. To build in EIF

1. Streamable-HTTP MCP transport with OAuth on-behalf-of and APIM key (`backend/agentic_service/mcp_transport.py`).
2. Settings and credential profiles from section 1, plus documentation in `config/deployment.env.example`.
3. A change poller that calls `list_changes` and records events through the internal Data Pipeline API.
4. File download through `get_content_link` into the artifact store, then parsing.
5. In Change Control, `get_approval` for the approval check and `record_outcome` for the close loop.
6. Contract tests against a stand-in MCP server, then acceptance against the customer's Windchill MCP server through APIM.

## 6. OSLC provider contract (alternative to MCP)

If the customer's PLM exposes a standard OSLC provider, or a small adapter in front of it, instead of an MCP server, EIF uses this path. The direction is the same: EIF calls the PLM, and the PLM calls no EIF API. All endpoints are relative to one base URL, `OSLC_REMOTE_BASE_URL`; EIF never follows a link outside it, including paging and discovery links.

| | What the PLM side provides | EIF side |
|---|---|---|
| 6.1 | OSLC discovery and query (read) | Implemented |
| 6.2 | Approval records (read) | Implemented |
| 6.3 | Outcome receipts (read) | Implemented |
| 6.4 | Change order and affected-item resources with ETags (read and write) | Implemented against a sandbox PLM; no live provider connected |

### 6.1 OSLC discovery and query (read) — Implemented

**Every request from EIF carries:**

| Header | Value |
|---|---|
| `Accept` | RDF/XML, Turtle or JSON-LD first; plain JSON last |
| `OSLC-Core-Version` | `2.0` |
| `Authorization` | `Bearer <service token>` (`OSLC_REMOTE_TOKEN`) |
| APIM subscription header | Added when the base URL is an APIM gateway |

**Service provider catalog**

```
GET {base}/{OSLC_REMOTE_CATALOG_PATH}        default path: oslc/catalog
```

EIF follows `serviceProvider` links (at most 8 lookups) to find a `queryCapability` whose `resourceType` matches what it needs. It reads `queryBase` from that capability.

| EIF name | OSLC resource type |
|---|---|
| `change-requests` | `http://open-services.net/ns/cm#ChangeRequest` |
| `requirements` | `http://open-services.net/ns/rm#Requirement` |
| `requirement-collections` | `http://open-services.net/ns/rm#RequirementCollection` |
| `test-cases` | `http://open-services.net/ns/qm#TestCase` |
| `test-results` | `http://open-services.net/ns/qm#TestResult` |
| `architecture-resources` | `http://open-services.net/ns/am#Resource` |

**Query**

```
GET {base}/{queryBase}?oslc.where=...&oslc.select=...&oslc.paging=true&oslc.pageSize=100
```

- EIF sends only these parameters: `oslc.where`, `oslc.select`, `oslc.orderBy`, `oslc.searchTerms`, `oslc.paging`, `oslc.pageSize`, `oslc.pageNum`.
- Paging: EIF follows `oslc:nextPage` while it stays under the base URL.
- Limits: 8 MiB per response (`OSLC_MAX_RESPONSE_BYTES`); 20 seconds per request by default (`OSLC_CLIENT_TIMEOUT_SECONDS`).

**Example:**

```
GET https://plm.customer.example/oslc/cm/query?oslc.where=dcterms:modified>"2026-12-01T00:00:00Z"&oslc.select=dcterms:identifier,dcterms:title,oslc_cm:status
```

**Requests EIF makes to its own users** (for reference; not called by the PLM)

| EIF endpoint | Purpose |
|---|---|
| `GET /oslc/remote/catalog` | Show the PLM catalog |
| `POST /oslc/remote/query/{resource_type}` | Run a query, body = the parameters above |
| `POST /oslc/remote/sync/{resource_type}` | Pull and stage a snapshot (needs an approval identity) |
| `GET /oslc/remote/sync`, `GET /oslc/remote/sync/{sync_id}` | List or read staged snapshots |

### 6.2 Approval records (read) — Implemented

Used when the PLM, not EIF, holds the approval of a corrective action (8D stage D6). EIF reads the record and checks that its scope matches exactly what EIF prepared.

```
GET {base}/{OSLC_APPROVAL_COLLECTION_PATH}/{approval_id}
```

- HTTPS and a service token are required.
- `approval_id`: 1–128 characters, letters, digits, `.`, `_` or `-`.
- 404 or 410 means "not found"; EIF does not proceed.

**Response (JSON, no extra fields allowed):**

```json
{
  "approval_id": "APR-2026-0042",
  "provider_revision": "B.3",
  "approved_by": "j.smith",
  "approved_at": "2026-12-02T14:05:00Z",
  "stage": "D6",
  "action": "authorize_correction",
  "decision": "approved",
  "scope": {
    "source_provider_id": "customer-plm",
    "source_change_id": "CR-1001",
    "external_order_id": "CN-2001",
    "governed_request_id": "REQ-2026-000012",
    "selected_option_iri": "https://eif-dt.example/ns/...#OPT-B",
    "affected_revision_iri": "https://eif-dt.example/ns/...#SHAFT-1500-B",
    "configuration_iri": "https://eif-dt.example/ns/...#CFG-IM1500-B",
    "handoff_digest": "<64 lowercase hex characters: SHA-256 of the EIF hand-off>"
  }
}
```

**Rules EIF enforces:**
- `approved_at` is an ISO 8601 time with a time zone, and not in the future.
- `source_provider_id` equals `OSLC_APPROVAL_PROVIDER_ID` (3–63 characters: lowercase letters, digits, `-`).
- Every `scope` field equals what EIF sent in its hand-off. Any difference rejects the approval.

### 6.3 Outcome receipts (read) — Implemented

After EIF delivers a corrective outcome, it reads back the PLM's receipt to confirm the PLM recorded that exact version.

```
GET {base}/{OSLC_OUTCOME_RECEIPT_COLLECTION_PATH}/{receipt_id}
```

**Response:**

```json
{
  "receipt_id": "RCPT-77",
  "provider_revision": "B.4",
  "received_at": "2026-12-02T15:10:00Z",
  "status": "recorded",
  "scope": {
    "source_provider_id": "customer-plm",
    "source_change_id": "CR-1001",
    "source_issue_id": null,
    "decision_run_id": "goal-...",
    "corrective_order_id": "CO-2026-000012",
    "outcome_digest": "<64 lowercase hex characters>"
  }
}
```

The same rules as 6.2 apply, using `OSLC_OUTCOME_RECEIPT_PROVIDER_ID`.

### 6.4 Change order write-back (read and write) — Implemented against a sandbox PLM

Change Impact writes the approved effectivity, disposition and release back to the PLM. The logic is built and tested against a sandbox PLM (`COEM_PLM_SANDBOX`). Connecting a live provider needs these two resource types.

| Resource | URI |
|---|---|
| Change order | `{change order URI}` |
| Affected item | `{change order URI}/affected-items/{item id}` |

**Read:** `GET` returns the resource and an `ETag` header.

```json
{ "type": "ChangeRequest", "id": "ECO-NB14-0031", "state": "In review", "released_plan": null }
```

```json
{
  "type": "AffectedItem",
  "id": "SSD-512-A",
  "change_order": "ECO-NB14-0031",
  "old": "<old revision>",
  "new": "<new revision>",
  "effectivity": { "SITE-AUS": "2027-01-18", "SITE-PEN": "2027-01-25" },
  "disposition": {}
}
```

**Write:** `PUT` with `If-Match: <ETag from the read>`. The PLM must answer **412 Precondition Failed** if the resource changed since the read.

The actions, in this order, each with an `Idempotency-Key`:

1. For each site: set `effectivity[site]` to the approved cutover date and `disposition[site]` to `{ "plan_hash": "...", "lines": [{ "bucket": "...", "action": "...", "quantity": n }] }`.
2. Release the change order: `state = "Released"`, `released_plan = <plan hash>`. Sent only after every step 1 action succeeded.

**How EIF behaves:**
- Before each write it reads a fresh copy. If the value differs from what was analyzed (drift), it stops and sends the plan back for re-analysis.
- After each write it reads again to confirm.
- On 412 or drift: remaining actions are not sent, and the approval is cancelled.
- On a transient failure: the run stops. A retry with the same key reads first; an action that already took effect is confirmed, not repeated.

**Mapping to OSLC CM:** the change order is an `oslc_cm:ChangeRequest`. `effectivity`, `disposition` and `released_plan` need a vendor mapping or the `ci:` extension (`https://eif-dt.example/ns/change-intelligence#`). EIF never sends a custom predicate to a provider that does not accept it. **Providers without ETag support fall back to manual transfer.**

### 6.5 EIF settings for the OSLC path

| Setting | Purpose |
|---|---|
| `OSLC_REMOTE_ENABLED` | `true` to enable 6.1–6.3 |
| `OSLC_REMOTE_BASE_URL` | PLM OSLC root or adapter base (HTTPS, no credentials in the URL) |
| `OSLC_REMOTE_TOKEN` | Service token |
| `OSLC_REMOTE_CATALOG_PATH` | Catalog path under the base (default `oslc/catalog`) |
| `OSLC_PROVIDER_APPROVALS_ENABLED`, `OSLC_APPROVAL_PROVIDER_ID`, `OSLC_APPROVAL_COLLECTION_PATH` | 6.2 |
| `OSLC_OUTCOME_RECEIPT_PROVIDER_ID`, `OSLC_OUTCOME_RECEIPT_ACTOR`, `OSLC_OUTCOME_RECEIPT_COLLECTION_PATH` | 6.3 |
| `OSLC_CLIENT_TIMEOUT_SECONDS`, `OSLC_MAX_RESPONSE_BYTES` | Limits |

## 7. Questions for the PLM team

1. PLM product and version; is an OSLC CM provider available, and which OSLC Core version?
2. Authentication: service account, OAuth on-behalf-of, or both? Is APIM in front?
3. Do change orders and affected items return ETags and honour `If-Match`?
4. How are effectivity per site, disposition and the released-plan reference stored (vendor attributes or the `ci:` extension)?
5. Can the PLM serve the approval and receipt records of 6.2 and 6.3, or should an adapter provide them?
6. Push or poll: is a tracked resource set (TRS) or webhook available, or should EIF poll?

---

## 8. Setup steps for Windchill and EIF (plain language)

This part explains, step by step, who sets up what. It replaces the former separate setup guide. Sections 0 to 7 above are the technical design; this section is the operator's checklist.

This guide explains, step by step, who sets up what so that EIF can read changes from Windchill and send back an approved result.

Read the status line first. Several parts of this integration are still planned and are not yet in the EIF software.

### 8.0 Status: what works today

| Part | Works today? | Notes |
| --- | --- | --- |
| EIF endpoints that receive a change and start a decision | Yes | Described in [the PLM event and decision API reference](api/PLM_EVENT_DECISION_API.md) |
| The Windchill MCP server (on the Windchill computer) | Not in EIF | Built by the customer or the Windchill team |
| The Azure API gateway (APIM) rule for Windchill | Not in EIF | Set up by the customer's Azure team |
| Windchill settings in EIF (`WINDCHILL_MCP_*`, `EIF_PLM_*`) | Partly | The poller settings are read and listed in `config/deployment.env.example`; the other settings in section 1.1 are planned |
| The EIF poller that asks Windchill for changes | Built; runs in `service-token` or `mcp-managed` mode | Needs the MCP server reachable and a credential for the chosen mode (section 2.4). The on-behalf-of token (section 3) is not built and is not needed for these modes |
| The streamable-HTTP connection from EIF to Windchill | Built in the poller's client (`backend/windchill_mcp/client.py`) | The agent catalog path (`mcp_transport.py`) still accepts stdio only |

So you can prepare the Windchill side and the Azure side now. You cannot run the whole flow end to end until the EIF parts are built.

### 8.0a Words used in this guide

- **Windchill**: the product where engineers create and approve changes.
- **MCP server**: a small program on the Windchill computer that answers EIF's questions, such as "what changed?".
- **APIM**: Azure's gateway. Every call from EIF to Windchill goes through it, so it can check the caller, limit traffic and block other computers.
- **Service account**: a Windchill user that EIF uses for read-only work.
- **Subscription key**: a secret that identifies EIF to APIM.
- **Poller**: the part of EIF that asks Windchill every few minutes whether anything changed.

### 8.1 Step 1. Windchill administrator

1. Create a read-only service account in Windchill. Give it read access to change requests, affected objects, CAPAs and parts. No write rights.
2. Confirm that Windchill REST services are on. Open this address while logged in as the service account. A list of change requests should appear:
   `https://<windchill-host>/Windchill/servlet/odata/ChangeMgmt/ChangeRequests`
3. Install the MCP server on the Windchill computer with the `wc_query` tool.
4. Add the attribute `EIF_SOURCE_ID` on change requests and fill it with the EIF case id (for example `CHG-INV-031`).
5. Make sure each change has its affected objects (parts, operations).
6. Ask quality to record the escape point on the CAPA for the same part: a line `Escape point: <text>` in Description or Request additional information, then save.
7. Build the attach job: it reads the EIF outbox folder, checks the `.sha256`, and attaches the `.json` and `.pdf` to the matching change.
8. Keep approval inside the normal Windchill workflow.
9. Agree with EIF which change types and product contexts EIF may read, and create two or three sample changes in a test copy.

Windchill does not need any EIF address or token. Windchill never calls EIF.

### 8.2 Step 2. Azure team (API gateway)

1. In APIM, publish the Windchill MCP server under the path `/wc-mcp`.
2. Add a rule that accepts only tokens issued for `api://windchill-mcp`.
3. Allow only EIF's computers to call it. Other computers should get "403 Forbidden".
4. Register an app in Microsoft Entra ID for `api://windchill-mcp`. Allow EIF's app to request tokens on behalf of the signed-in person.
5. Create an APIM subscription key for EIF. Give it to the EIF administrator through a secure channel, not by plain email.

### 8.3 Step 3. EIF administrator

Do these after the EIF features are installed.

1. Set the secrets as environment variables on the EIF host, not in files: `WINDCHILL_MCP_APIM_KEY` (the APIM subscription key, if APIM requires one), `SPEED_EVENT_TOKEN` (the event token for the PLM source), and in `service-token` mode `WINDCHILL_MCP_SERVICE_TOKEN` (the Windchill service credential). In `mcp-managed` mode no Windchill credential is set on EIF. The Entra client secret is needed only once the on-behalf-of token is built; it then goes in **Admin → Service credentials**. Do not put any of them in `.env.local` or in a file in the repository.
2. Add the settings to the environment file. These are the names the code reads; `config/deployment.env.example` has the full list with placeholders:

   ```text
   WINDCHILL_MCP_ENABLED=true
   WINDCHILL_MCP_URL=https://azdtapimanager.azure-api.net/wc-mcp/mcp
   WINDCHILL_MCP_CHANGE_NUMBERS_FILE=<file with one change number per line>
   WINDCHILL_MCP_POLL_SECONDS=120
   EIF_PLM_DATA_BASE=http://127.0.0.1:8019
   EIF_PLM_SOURCE_ID=<value printed by setup_source>
   WINDCHILL_MCP_AUTH=service-token            # or mcp-managed, which also needs WINDCHILL_MCP_AUTH_ACKNOWLEDGED=true
   EIF_PLM_SOURCE_OWNER=<identity behind SPEED_EVENT_TOKEN>
   ```

   To switch the integration off, set `WINDCHILL_MCP_ENABLED=false`. Nothing else needs to change.
3. Register the PLM source once per environment with the setup script (section 2.4). Set the three values it reads first, in the same PowerShell window (they are not read from `.env.local`):

   ```powershell
   $env:SPEED_PATH_APPROVAL_TOKEN = "<approval token>"
   $env:GRAPH_READ_TOKEN = "<read token>"
   $env:EIF_PLM_DATA_BASE = "http://<EIF host>:8019"   # plain HTTP to a private address also needs ALLOW_INSECURE_INTERNAL_HTTP=true
   ```

   Then run the script. Its output gives the value for `EIF_PLM_SOURCE_ID`:

   ```powershell
   backend\.dt_venv\Scripts\python.exe -m backend.windchill_mcp.setup_source --owner "<identity behind SPEED_EVENT_TOKEN>" --source-id windchill-prod
   ```

   **How the source ID is chosen.** Nobody takes it from Windchill. The EIF administrator picks it when the source is first registered: a lowercase name of 3 to 63 characters that starts with a letter and uses only letters, digits and dashes, for example `windchill-prod`. It appears in the event URL, `/api/v1/pipeline/speed/plm/sources/{source_id}/events`, and must match `EIF_PLM_SOURCE_ID` exactly. It is not a Windchill ID and is not sent in the event body. The source must belong to the account behind `SPEED_EVENT_TOKEN`; the script refuses a source owned by someone else. Running the script again with the same name approves and checks the same source.

### 8.4 Step 4. Check each link in order

Do not skip ahead. If a check fails, fix it before the next one.

| # | Check | Who | Expected result |
| --- | --- | --- | --- |
| 1 | A computer that is not on the EIF list calls the Windchill address | Azure team | Refused (403) |
| 2 | EIF runs the change request query (`wc_query`, ChangeRequests) with the test account | EIF admin | A change request comes back |
| 3 | EIF runs the change request query with AffectedObjects on one of those changes | EIF admin | Number, state and affected objects come back |
| 4 | EIF records one change through `POST /api/v1/pipeline/speed/plm/sources/{source_id}/events` | EIF admin | Answer `202` with a tracking ID |
| 5 | EIF starts the decision for that tracking ID | EIF admin | Answer `202` with a run ID |
| 6 | A person approves the EIF change request in Change Control; the decision runs | EIF admin | Outcome `.json`, `.json.sha256` and `.pdf` appear in the outbox folder |
| 7 | The Windchill attach job runs, twice | Windchill admin | Both files are attached to the change once |

### 8.5 If something goes wrong

| What you see | Likely cause | What to do |
| --- | --- | --- |
| `403` from APIM | EIF's computer is not on the allowed list | Azure team adds it |
| `401` from APIM or Windchill | Wrong or expired token or key | Check the Entra app and the APIM key |
| `404` from EIF on the event step | Source not approved, not enabled, or owned by another account | Approve the source as the owning account |
| `409` from EIF on the event step | The same event ID was sent with different content | Use a new event ID for the new change |
| Outcome is "needs evidence" | No `EIF_SOURCE_ID` on the change, or no `Escape point:` line on a CAPA sharing an affected part | Fill the attribute or the CAPA line and save; EIF picks it up next poll |
| Change never appears in EIF | No affected objects, or outside the service account's contexts | Add affected objects or grant read access |
| Attach job skips a file | Change iteration moved on since EIF read it | Wait for EIF's next outcome for the new iteration |

### 8.6 What is still missing before the first real test

- The on-behalf-of token for the person is not built. The poller and its MCP client run in `service-token` or `mcp-managed` mode.
- The sender-versus-pull design (section 2.1) is not decided, so the flow in sections 0 and 2.1 is not final.
- The streamable-HTTP transport in the agent catalog (`mcp_transport.py`) is not built; the poller uses its own client.
- The `WINDCHILL_MCP_*` and `EIF_PLM_*` settings are listed in `config/deployment.env.example`, with placeholders only.
- The Windchill tool names and inputs are proposed. The real MCP server may use other names.

Ask the EIF development team for the release that includes these parts before starting step 3.
