# Windchill MCP integration

**Status:** design. Items marked **Implemented** exist in this repository today. Items marked **Proposed** are part of the design and still to build; names may change when the Windchill MCP server's real tool list is known.

**Principle:** all PLM communication goes through the Windchill MCP API. The MCP server runs on the Windchill VM and is published through Azure API Management (APIM). EIF is always the caller. **Windchill calls no EIF API**, and EIF exposes no endpoint to Windchill.

```
EIF (agentic service, change poller, change control)
   │  HTTPS: MCP tools/call, OAuth token for the person, APIM key, trace headers
   ▼
Azure APIM  /windchill-mcp   (validate-jwt, identity pass-through, quota, size and timeout limits)
   ▼
Windchill MCP server (Windchill VM)  ──►  Windchill REST services / vault
```

## 1. Where the Windchill MCP endpoint is configured in EIF

Configuration is per environment. Leaving `WINDCHILL_MCP_ENABLED` unset or false disables the integration without code changes.

### 1.1 Settings: `.env.local` (Proposed)

Documented for operators in `config/deployment.env.example`.

| Setting | Example | Purpose |
|---|---|---|
| `WINDCHILL_MCP_ENABLED` | `true` | Turns the integration on for this environment |
| `WINDCHILL_MCP_URL` | `https://<apim-host>/windchill-mcp/mcp` | APIM-published MCP endpoint (streamable HTTP) |
| `WINDCHILL_MCP_AUDIENCE` | `api://windchill-mcp` | OAuth audience/scope APIM validates |
| `WINDCHILL_MCP_POLL_SECONDS` | `120` | How often EIF calls `list_changes` (the detection delay) |
| `WINDCHILL_MCP_CHANGE_TYPES` | `ProblemReport,ChangeRequest,ChangeNotice` | Change object types EIF watches |
| `WINDCHILL_MCP_TIMEOUT_SECONDS` | `60` | Per-call timeout; keep below the APIM timeout |
| `WINDCHILL_MCP_PAGE_SIZE` | `200` | Page size for BOM, where-used and change lists |
| `WINDCHILL_MCP_MAX_RESPONSE_BYTES` | `8388608` | Largest accepted tool response; files use download links instead |

### 1.2 Secrets: EIF central credential store (Proposed profiles)

Secrets never go in `.env.local`, `catalog.json`, prompts or logs. They are registered in Admin → Service credentials (PostgreSQL table `eif_api_credentials`).

| Credential profile | Holds |
|---|---|
| `WINDCHILL_MCP_APIM_KEY` | APIM subscription key for the `/windchill-mcp` API |
| `WINDCHILL_MCP_CLIENT_SECRET` | Entra app registration secret used to obtain tokens for the person (on-behalf-of) |

These profile names must be added to `PROFILES` in `backend/eif_platform/credentials.py`.

### 1.3 MCP server and tools: `backend/agentic_service/catalog.json`

**Implemented:** the `mcp_servers` and `tools` sections, MCP tool listing and calls (`backend/agentic_service/mcp_transport.py`), and catalog validation (`backend/agentic_service/catalog_contract.py`).

**Limitation:** the transport accepts only `stdio` servers today. A remote Windchill MCP server needs a **streamable-HTTP transport** in `mcp_transport.py` (Proposed).

Proposed server entry. The URL comes from settings, and secrets come from the credential store:

```json
{
  "id": "windchill",
  "transport": "streamable-http",
  "url_env": "WINDCHILL_MCP_URL",
  "enabled_env": "WINDCHILL_MCP_ENABLED",
  "auth": {"type": "oauth-obo", "audience_env": "WINDCHILL_MCP_AUDIENCE", "client_secret_profile": "WINDCHILL_MCP_CLIENT_SECRET"},
  "headers_from_credentials": {"Ocp-Apim-Subscription-Key": "WINDCHILL_MCP_APIM_KEY"},
  "timeout_env": "WINDCHILL_MCP_TIMEOUT_SECONDS",
  "operations": ["plm.read", "plm.outcome"]
}
```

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
| `POST /api/v1/pipeline/speed/plm/sources/{source_id}/events` (Data Pipeline 8119) | Windchill pushes a PR/CR event | Called internally by the EIF change poller |
| `POST /api/v1/pipeline/speed/plm/sources/{source_id}/file-events` | Windchill pushes an event with a file | Not used; files arrive through `get_content_link` |
| `GET /api/v1/change-control/corrective-orders/{run_id}/provider-outcome` (Change Control 8115) | Windchill pulls the outcome | Replaced by EIF calling `record_outcome` |
| `POST /api/v1/change-control/corrective-orders/{run_id}/provider-outcome/acknowledgment` | Windchill acknowledges the outcome | Replaced by the `record_outcome` result |

### 2.2 EIF APIs used inside the flow (Implemented, internal)

Called by EIF components or by people in the EIF UI. None of them is reachable from Windchill.

| Step | Service | Method and path | Caller |
|---|---|---|---|
| Record a detected change | Data Pipeline 8119 | `POST /api/v1/pipeline/speed/plm/sources/{source_id}/events` | EIF change poller (Proposed component) |
| Prepare evidence | Data Pipeline 8119 | `POST /api/v1/pipeline/speed/plm/sources/{source_id}/events/{tracking_id}/prepare` | Poller / agent |
| Start the decision | Agentic 8112 | `POST /api/v1/plm-events/{tracking_id}/decision` | Poller |
| Read decision status | Agentic 8112 | `GET /api/v1/plm-events/{tracking_id}/decision` | EIF UI |
| Root-cause sign-off | Agentic 8112 | `POST /api/v1/plm-decisions/goals/{run_id}/rca-signoff` | Engineer in EIF UI |
| Correction selection | Agentic 8112 | `POST /api/v1/plm-decisions/goals/{run_id}/correction-selection` | Engineer in EIF UI |
| Correction hand-off | Agentic 8112 | `GET /api/v1/plm-decisions/goals/{run_id}/correction-handoff` | Change Control |
| Corrective order | Change Control 8115 | `POST /api/v1/change-control/corrective-orders/{run_id}` | EIF, with `Idempotency-Key` |
| Approval check | Change Control 8115 | `POST /api/v1/change-control/corrective-orders/{run_id}/provider-authorization` | EIF; reads the Windchill approval through `get_approval` (Proposed) |
| Outcome | Change Control 8115 | `GET /api/v1/change-control/corrective-orders/{run_id}/outcome` | EIF UI |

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
