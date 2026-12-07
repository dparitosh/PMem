# Windchill MCP integration

**Status:** design. Items marked **Implemented** exist in this repository today. Items marked **Proposed** are part of the design and still to build; names may change when the Windchill MCP server's real tool list is known.

**Principle:** all PLM communication goes through the Windchill MCP API. The MCP server runs on the Windchill VM and is published through Azure API Management (APIM). EIF is always the caller. **Windchill calls no EIF API**, and EIF exposes no endpoint to Windchill.

```
EIF (agentic service, change poller, change control)
   │  HTTPS: MCP tools/call, OAuth token for the person, APIM key, trace headers
   ▼
Azure APIM  /wc-mcp   (validate-jwt, identity pass-through, quota, size and timeout limits)
   ▼
Windchill MCP server (Windchill VM)  ──►  Windchill REST services / vault
```

## 0. What the Windchill team does in their system

Windchill stays the system of record. EIF only reads from it and, after a person approves in Windchill, writes one outcome back. The Windchill team **installs nothing from EIF** and **configures no EIF URL, webhook or token** in Windchill.

### 0.1 Checklist for the Windchill administrator

| # | Task | Where | Done when |
|---|---|---|---|
| 1 | Create a **service account** (or enable OAuth on-behalf-of) that can read change objects, parts, BOMs, documents and approvals. Give it write access **only** to the field or object that stores the EIF outcome | Windchill: Participants, Policy Administration (ACLs) | The account can open a PR/CR/CN and its affected parts, but cannot edit parts or change state |
| 2 | Decide which change types and contexts EIF may see (for example `ProblemReport`, `ChangeRequest`, `ChangeNotice` in product X) | Windchill contexts and ACLs | List of types and products agreed with EIF |
| 3 | Make sure the **REST services** are enabled (Windchill REST Services / WRS, OData domains `ChangeMgmt`, `ProdMgmt`, `DocMgmt`) | Windchill server | `GET /Windchill/servlet/odata/ChangeMgmt/ChangeRequests` answers for the service account |
| 4 | Install and run the **MCP server** on the Windchill VM, exposing the 8 tools in section 2.3 on top of those REST services. If MCP is not possible, expose the OSLC/REST resources in section 6 instead | Windchill VM | The tool list returns `list_changes` … `record_outcome` |
| 5 | Add **one place to store the EIF outcome** on the change: an IBA (soft attribute) such as `EIF_OUTCOME_ID` and `EIF_OUTCOME_DIGEST`, or an attached document | Type and Attribute Management | Attribute visible on the change notice type |
| 6 | Keep the **approval inside the Windchill workflow**: the CCB / change admin approves the corrective action as a normal workflow task. `get_approval` returns that task's approver, decision, time and the approved iteration | Workflow template of the change notice | A test change shows approver and decision through `get_approval` |
| 7 | Make writes safe: `record_outcome` must reject the call if the change iteration differs from `expected_iteration`, and return the same receipt for a repeated `idempotency_key` | MCP server | Two identical calls create one receipt |
| 8 | Large files: return a **short-lived download link** (`get_content_link`), never file bytes in the tool response | MCP server / vault | Link expires after a few minutes |
| 9 | Give EIF a **test context** with 2–3 sample changes (PR → CR → CN with affected parts and a BOM) | Windchill test or staging server | EIF contract tests pass against it |
| 10 | Answer the questions in section 7 | — | Answers sent to the EIF team |

### 0.2 Checklist for the Azure / network team

| # | Task | Done when |
|---|---|---|
| 1 | Publish the MCP server through APIM as `/wc-mcp` with the policies in section 1.4 | EIF hosts reach it; other hosts get 403 |
| 2 | Register an Entra app for the audience `api://windchill-mcp` and allow EIF's app on-behalf-of | Token for a test user is accepted by APIM |
| 3 | Issue an APIM subscription key for EIF and hand it to the EIF administrator (not by email in plain text) | Key stored in EIF Admin → Service credentials |

### 0.3 What the Windchill team hands to EIF

- MCP endpoint URL through APIM (or the OSLC base URL).
- OAuth audience and tenant, and the APIM subscription key (secure channel).
- The change types, contexts and the name of the outcome attribute.
- A test context with sample changes.

### 0.4 What Windchill users see day to day

- Changes are created, reviewed and approved in Windchill exactly as today.
- After the CCB approves in Windchill, the EIF outcome (receipt ID and digest) appears in the outcome attribute of the change notice.
- Nothing in Windchill depends on EIF being up. If EIF is down, Windchill works normally and EIF catches up on the next poll.

## 1. Where the Windchill MCP endpoint is configured in EIF

Configuration is per environment. Leaving `WINDCHILL_MCP_ENABLED` unset or false disables the integration without code changes.

### 1.1 Settings: `.env.local` (Proposed)

Documented for operators in `config/deployment.env.example`.

| Setting | Example | Purpose |
|---|---|---|
| `WINDCHILL_MCP_ENABLED` | `true` | Turns the integration on for this environment |
| `WINDCHILL_MCP_URL` | `https://azdtapimanager.azure-api.net/wc-mcp/mcp` | APIM-published MCP endpoint (streamable HTTP) |
| `WINDCHILL_MCP_AUDIENCE` | `api://windchill-mcp` | OAuth audience/scope APIM validates |
| `WINDCHILL_MCP_POLL_SECONDS` | `120` | How often EIF calls `list_changes` (the detection delay) |
| `WINDCHILL_MCP_CHANGE_TYPES` | `ProblemReport,ChangeRequest,ChangeNotice` | Change object types EIF watches |
| `WINDCHILL_MCP_KIND_ATTRIBUTE` | `EIF_KIND` | Name of the marker attribute that tells a CAPA from a plain change request (Proposed) |
| `WINDCHILL_MCP_TIMEOUT_SECONDS` | `60` | Per-call timeout; keep below the APIM timeout |
| `WINDCHILL_MCP_PAGE_SIZE` | `200` | Page size for BOM, where-used and change lists |
| `WINDCHILL_MCP_MAX_RESPONSE_BYTES` | `8388608` | Largest accepted tool response; files use download links instead |

### 1.2 Secrets: EIF central credential store (Proposed profiles)

Secrets never go in `.env.local`, `catalog.json`, prompts or logs. They are registered in Admin → Service credentials (PostgreSQL table `eif_api_credentials`).

| Credential profile | Holds |
|---|---|
| `WINDCHILL_MCP_APIM_KEY` | APIM subscription key for the `/wc-mcp` API |
| `WINDCHILL_MCP_CLIENT_SECRET` | Entra app registration secret used to obtain tokens for the person (on-behalf-of) |

These profile names must be added to `PROFILES` in `backend/eif_platform/credentials.py`.

### 1.3 MCP server and tools: `backend/agentic_service/catalog.json`

**Implemented:** the `mcp_servers` and `tools` sections, MCP tool listing and calls (`backend/agentic_service/mcp_transport.py`), and catalog validation (`backend/agentic_service/catalog_contract.py`).

**Limitation:** the transport accepts only `stdio` servers today. A remote Windchill MCP server needs a **streamable-HTTP transport** in `mcp_transport.py` (Proposed).

Proposed server entry. The URL comes from settings, and secrets come from the credential store:

Server entry used for this environment. The URL and the operation names come from the Windchill configuration supplied by the customer:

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

APIM requires the subscription key on every call. EIF sends it in the `Ocp-Apim-Subscription-Key` header, read from the `WINDCHILL_MCP_APIM_KEY` credential profile (section 1.2). Its value is never written in the configuration file.

Proposed tool entries. Use one entry per Windchill MCP tool; `mutates` drives approval and agent restrictions:

```json
{"id": "windchill.get_change", "transport": "mcp", "server_id": "windchill", "mutates": false}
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

**None.** In the all-MCP design Windchill does not call EIF. The following EIF APIs were candidates for Windchill to call. They stay internal and must **not** be published to Windchill through APIM:

| EIF API (Implemented) | Earlier purpose | Now |
|---|---|---|
| `POST /api/v1/pipeline/speed/plm/sources/{source_id}/events` (Data Pipeline 8019) | Windchill pushes a PR/CR event | Called internally by the EIF change poller |
| `POST /api/v1/pipeline/speed/plm/sources/{source_id}/file-events` | Windchill pushes an event with a file | Not used; files arrive through `get_content_link` |
| `GET /api/v1/change-control/corrective-orders/{run_id}/provider-outcome` (Change Control 8015) | Windchill pulls the outcome | Replaced by EIF calling `record_outcome` |
| `POST /api/v1/change-control/corrective-orders/{run_id}/provider-outcome/acknowledgment` | Windchill acknowledges the outcome | Replaced by the `record_outcome` result |

### 2.2 EIF APIs used inside the flow (Implemented, internal)

Called by EIF components or by people in the EIF UI. None of them is reachable from Windchill.

| Step | Service | Method and path | Caller |
|---|---|---|---|
| Record a detected change | Data Pipeline 8019 | `POST /api/v1/pipeline/speed/plm/sources/{source_id}/events` | EIF change poller (Proposed component) |
| Prepare evidence | Data Pipeline 8019 | `POST /api/v1/pipeline/speed/plm/sources/{source_id}/events/{tracking_id}/prepare` | Poller / agent |
| Start the decision | Agentic 8012 | `POST /api/v1/plm-events/{tracking_id}/decision` | Poller |
| Read decision status | Agentic 8012 | `GET /api/v1/plm-events/{tracking_id}/decision` | EIF UI |
| Root-cause sign-off | Agentic 8012 | `POST /api/v1/plm-decisions/goals/{run_id}/rca-signoff` | Engineer in EIF UI |
| Correction selection | Agentic 8012 | `POST /api/v1/plm-decisions/goals/{run_id}/correction-selection` | Engineer in EIF UI |
| Correction hand-off | Agentic 8012 | `GET /api/v1/plm-decisions/goals/{run_id}/correction-handoff` | Change Control |
| Corrective order | Change Control 8015 | `POST /api/v1/change-control/corrective-orders/{run_id}` | EIF, with `Idempotency-Key` |
| Approval check | Change Control 8015 | `POST /api/v1/change-control/corrective-orders/{run_id}/provider-authorization` | EIF; reads the Windchill approval through `get_approval` (Proposed) |
| Outcome | Change Control 8015 | `GET /api/v1/change-control/corrective-orders/{run_id}/outcome` | EIF UI |

### 2.3 Windchill MCP tools EIF calls (Proposed contract)

| Tool | Read/write | Input | Must return |
|---|---|---|---|
| `list_changes` | read | `modified_since`, `types`, `limit`, `cursor` | id, type, number, iteration, lifecycle state, modified time, next cursor |
| `get_change` | read | change id | number, name, type and attributes, state, iteration, links to PR/CR/CN |
| `get_affected_objects` | read | change id, `limit`, `cursor` | affected and resulting objects with number, revision, iteration, view, state |
| `get_bom` | read | part, revision, view, depth, `limit`, `cursor` | usage lines with quantity, unit, find number; truncation flag |
| `get_documents` | read | part or change id | related documents with number, revision, type, content items |
| `get_content_link` | read | content item id | short-lived download URL, size, SHA-256 if available |
| `get_approval` | read | change id | approver, decision, time, approved iteration |
| `record_outcome` | **write** | change id, expected iteration, outcome digest, `idempotency_key` | receipt id; same receipt when the key repeats |

## 3. What every EIF call to the Windchill MCP API carries

- `Authorization: Bearer <token for the person>`, obtained on behalf of the user who started the agent run, plus the APIM subscription key.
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

Example: the tool result the agent receives for `get_change`, shown in the form EIF passes on (illustrative values):

```json
{
  "tool": "windchill.get_change",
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

EIF classifies each change from two fields that `get_change` returns:

1. **Windchill type** (`type`): `ProblemReport` is a PR; `ChangeRequest` and `ChangeNotice` are changes.
2. **Marker attribute** (named by `WINDCHILL_MCP_KIND_ATTRIBUTE`, default `EIF_KIND`): when it is set to `CAPA`, the change is a CAPA, whatever its Windchill type.

| Windchill type | `EIF_KIND` | EIF kind |
| --- | --- | --- |
| `ProblemReport` | any | PR |
| `ChangeRequest` or `ChangeNotice` | `CAPA` | CAPA |
| `ChangeRequest` or `ChangeNotice` | not set or other | Change |

The attribute is a soft attribute (IBA) on the change, set by the Windchill administrator (section 0.1, step 5). EIF only reads it; it never writes it. A change whose attribute is missing is classified as a plain change and shown with a warning, so a missing marker is visible instead of silently wrong.

## 4. Known challenges and design answers

| Challenge | Design answer |
|---|---|
| What the MCP server exposes | Agree the tool contract in 2.3 before build |
| Permissions | Identity pass-through in APIM; agent runs act within the person's scope |
| Large files | `get_content_link` plus streaming into the SHA-256 artifact store |
| Data changing mid-run | Record the iteration or ETag; re-check before `record_outcome` |
| Large results | Paged tools and timeouts inside APIM limits |
| Writes | `record_outcome` de-duplicates on the idempotency key; writes only after human approval, inside the Windchill workflow |
| No push from MCP | EIF polls `list_changes`; MCP subscriptions if the server supports them |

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
