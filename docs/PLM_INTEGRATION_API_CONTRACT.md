# PLM integration API contract

**Audience:** the customer's PLM integration team.
**Status:** 2026-12-03. Each section says whether the EIF side is **Built** or **Proposed**.

## 1. Direction

EIF calls the PLM. The PLM does not call EIF.

- EIF reads PLM data and approvals, and writes back only after a named person approves.
- EIF publishes no API for the PLM to call. Its internal event and outcome endpoints are not exposed through APIM.
- The PLM side therefore provides the endpoints below. They can be served by the PLM's own OSLC provider or by a small adapter in front of it.

| # | What the PLM side provides | EIF side |
|---|---|---|
| 2 | OSLC discovery and query (read) | Built |
| 3 | Approval records (read) | Built |
| 4 | Outcome receipts (read) | Built |
| 5 | Change order and affected-item resources with ETags (read and write) | Built against a sandbox PLM; live provider not yet connected |
| 6 | Windchill MCP tools (alternative to sections 2–5) | Proposed |

All endpoints are relative to one base URL, `OSLC_REMOTE_BASE_URL`. EIF never follows a link outside that base, including paging and discovery links.

## 2. OSLC discovery and query (read) — Built

**Every request from EIF carries:**

| Header | Value |
|---|---|
| `Accept` | RDF/XML, Turtle or JSON-LD first; plain JSON last |
| `OSLC-Core-Version` | `2.0` |
| `Authorization` | `Bearer <service token>` (`OSLC_REMOTE_TOKEN`) |
| APIM subscription header | Added when the base URL is an APIM gateway |

**2.1 Service provider catalog**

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

**2.2 Query**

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

**2.3 Requests EIF makes to its own users** (for reference; not called by the PLM)

| EIF endpoint | Purpose |
|---|---|
| `GET /oslc/remote/catalog` | Show the PLM catalog |
| `POST /oslc/remote/query/{resource_type}` | Run a query, body = the parameters above |
| `POST /oslc/remote/sync/{resource_type}` | Pull and stage a snapshot (needs an approval identity) |
| `GET /oslc/remote/sync`, `GET /oslc/remote/sync/{sync_id}` | List or read staged snapshots |

## 3. Approval records (read) — Built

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

## 4. Outcome receipts (read) — Built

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

The same rules as section 3 apply, using `OSLC_OUTCOME_RECEIPT_PROVIDER_ID`.

## 5. Change order write-back (read and write) — Built against a sandbox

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

## 6. Windchill MCP tools — Proposed

An alternative to sections 2–5 when the customer exposes Windchill through an MCP server. The tool list, inputs and required outputs are in [WINDCHILL_MCP_INTEGRATION.md §2.3](WINDCHILL_MCP_INTEGRATION.md): `list_changes`, `get_change`, `get_affected_objects`, `get_bom`, `get_documents`, `get_content_link`, `get_approval` and `record_outcome`. The EIF client for these tools is not built yet.

## 7. Headers on calls that EIF's agents start

| Header | Meaning |
|---|---|
| `Authorization: Bearer ...` | Service token today; per-user on-behalf-of token in the MCP design |
| `X-Request-ID`, `traceparent` | One ID across APIM, the adapter and PLM logs |
| `X-EIF-Initiator: agent`, `X-EIF-Agent-Run` | Marks calls made inside an agent run |
| `Idempotency-Key` | On every write |

Agents only read. Writes happen only after a named person approves the exact plan in EIF.

## 8. EIF settings

| Setting | Purpose |
|---|---|
| `OSLC_REMOTE_ENABLED` | `true` to enable sections 2–4 |
| `OSLC_REMOTE_BASE_URL` | PLM OSLC root or adapter base (HTTPS, no credentials in the URL) |
| `OSLC_REMOTE_TOKEN` | Service token |
| `OSLC_REMOTE_CATALOG_PATH` | Catalog path under the base (default `oslc/catalog`) |
| `OSLC_PROVIDER_APPROVALS_ENABLED`, `OSLC_APPROVAL_PROVIDER_ID`, `OSLC_APPROVAL_COLLECTION_PATH` | Section 3 |
| `OSLC_OUTCOME_RECEIPT_PROVIDER_ID`, `OSLC_OUTCOME_RECEIPT_ACTOR`, `OSLC_OUTCOME_RECEIPT_COLLECTION_PATH` | Section 4 |
| `OSLC_CLIENT_TIMEOUT_SECONDS`, `OSLC_MAX_RESPONSE_BYTES` | Limits |

## 9. Questions for the PLM team

1. PLM product and version; is an OSLC CM provider available, and which OSLC Core version?
2. Authentication: service account, OAuth on-behalf-of, or both? Is APIM in front?
3. Do change orders and affected items return ETags and honour `If-Match`?
4. How are effectivity per site, disposition and the released-plan reference stored (vendor attributes or the `ci:` extension)?
5. Can the PLM serve the approval and receipt records of sections 3 and 4, or should an adapter provide them?
6. Push or poll: is a tracked resource set (TRS) or webhook available, or should EIF poll?
