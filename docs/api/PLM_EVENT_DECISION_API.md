# PLM event and decision API reference

This page describes the EIF endpoints that receive a PLM change event, prepare it for processing, and start and read a decision. It is taken from the implementation in `backend/data_pipeline_service/speed_router.py` and `backend/agentic_service/goal_routes.py`.

It does not describe the Windchill MCP server. The Windchill read tool EIF uses (`wc_query`) runs on the customer's Windchill MCP server and are described in [WINDCHILL_MCP_INTEGRATION.md](../WINDCHILL_MCP_INTEGRATION.md). Nothing in this page is called by Windchill.

The live API is also served by each service at `/openapi.json` and `/docs`.

## Services and base paths

| Service | Port | Base path | Used for |
| --- | --- | --- | --- |
| Data pipeline | 8019 | `/api/v1/pipeline/speed` | Record an event, read its status, prepare it |
| Agentic control plane | 8012 | `/api/v1` | Start and read the decision |

Routes are relative to the base URL of the service, for example `http://<EIF host>:8019`.

## Authentication

Every request carries one of these:

- `Authorization: Bearer <key>`, or
- `X-API-Key: <key>`.

The key is checked against a named secret, depending on the endpoint:

| Endpoint group | Secret | Notes |
| --- | --- | --- |
| Record and prepare an event | `SPEED_EVENT_TOKEN` | The key identifies the caller. |
| Read an event status | `SPEED_EVENT_TOKEN` | The caller must also be the one who recorded the event. |
| Start and read a decision | `GRAPH_READ_TOKEN` | Internal service-to-service read token. |

When `AUTH_MODE=disabled`, the caller must be on the loopback address and `EIF_ALLOW_INSECURE_LOCAL_AUTH=true` must be set. Do not use this outside a local test.

Store these keys as described in the installation runbook. The credential store is the PostgreSQL table `eif_api_credentials` when the deployment uses PostgreSQL.

## 1. Record a PLM event

`POST /api/v1/pipeline/speed/plm/sources/{source_id}/events` (data pipeline, 8019)

Records one change event for an approved PLM source. The event is stored as a retained JSON artifact.

**Authorization:** the source must be approved, enabled and owned by the caller. Otherwise the response is `404`.

**Request body (JSON).** Unknown fields are rejected.

| Field | Required | Rules |
| --- | --- | --- |
| `event_id` | yes | 1–128 characters, no leading or trailing space |
| `standard` | yes | 1–64 characters |
| `occurred_at` | yes | 1–64 characters |
| `object_id` | yes | 1–512 characters |
| `revision` | yes | 1–128 characters |
| `decision_question` | yes | 1–2000 characters |
| `records` | yes | JSON object |
| `change_id` | no | Source change identifier, up to 256 characters |
| `issue_id` | no | Quality issue identifier, up to 256 characters |
| `revision_uri` | no | Starts with `https://`, `http://` or `urn:`, up to 1024 characters |
| `configuration_context` | no | Up to 1024 characters |
| `analytics_configuration_context` | no | Up to 1024 characters |
| `decision_type` | no | `permanent_correction`, `advisory`, or null |
| `decision_projection` | no | Object; see the model in `speed_router.py` |

Two further rules apply:

- The event must name a source change (`change_id`) or a quality issue (`issue_id`).
- `decision_projection` requires `change_id`.

**Responses**

| Status | Meaning |
| --- | --- |
| `202` | Accepted. Body: `tracking_id`, `source_id`, `status`, `reconciliation_id` (null until reconciled), `decision_path`. |
| `202` with `"idempotent": true` | The same `event_id` was sent again with the same payload. |
| `404` | Source not approved, not enabled, or not owned by the caller. |
| `409` | The same `event_id` was reused with a different payload. |
| `422` | Validation failed. |

`tracking_id` is derived from the source and `event_id`, and starts with `plm-`.

## 2. Record a PLM event with a source file

`POST /api/v1/pipeline/speed/plm/sources/{source_id}/file-events` (data pipeline, 8019)

Same as section 1, plus an attached source file. The request is `multipart/form-data`:

| Part | Type | Rules |
| --- | --- | --- |
| `event` | form field | The event JSON from section 1. Up to 1 MiB. `records` may be omitted and defaults to `{}`. |
| `file` | file | Non-empty. Size is limited by the ingestion upload limit. File name must be valid and free of control characters. |

The file is stored as an artifact of kind `plm-event-source`. The response is the same as section 1; the stored file is referenced in the retained event.

**Errors:** `422` for an invalid event, file name or empty file; `404` and `409` as in section 1.

## 3. Read an event status

`GET /api/v1/pipeline/speed/plm/sources/{source_id}/events/{tracking_id}` (data pipeline, 8019)

**Authorization:** `SPEED_EVENT_TOKEN`, and the caller must have recorded the event.

**Response `200`:**

```json
{
  "tracking_id": "plm-…",
  "source_id": "…",
  "status": "…",
  "reconciliation_id": null,
  "decision_path": "/api/v1/plm-events/plm-…/decision"
}
```

When the event has been reconciled, the response may also include `processing`, which describes the lineage of the reconciliation.

`status` values seen in the code include `ready_for_approved_publication`, `quarantined` and `published`. The full list is not documented in the code.

**Errors:** `404` if the event is not found or was not recorded by the caller.

## 4. Prepare an event for processing

`POST /api/v1/pipeline/speed/plm/sources/{source_id}/events/{tracking_id}/prepare` (data pipeline, 8019)

Prepares a retained event as a change request. Approval is handled by Change Control, not by this call.

**Request body:**

```json
{ "job_id": "…", "version": "1.2.3" }
```

`job_id` is 1–128 characters. `version` must match `x.y.z` with digits.

**Response `202`:**

```json
{
  "tracking_id": "plm-…",
  "reconciliation_id": "…",
  "processing_change_id": "…",
  "change_request_number": "…",
  "status": "…"
}
```

**Errors**

| Status | Meaning |
| --- | --- |
| `404` | Event not found or not recorded by the caller. |
| `409` | Validation requires correction, or the retained event could not be prepared (for example its digest no longer matches). |
| `422` | Request body is invalid. |

## 5. Start the decision

`POST /api/v1/plm-events/{tracking_id}/decision` (agentic control plane, 8012)

Starts a decision run for a recorded event. The agentic service loads the decision evidence from the data pipeline (see section 8), then starts a goal run.

**Authorization:** `GRAPH_READ_TOKEN`.

**Idempotency:** the run identifier is derived from the owner and the event. Calling the endpoint again for the same event returns the existing run and does not start a new one.

**Response `202`:**

```json
{
  "run_id": "goal-…",
  "status": "…",
  "updated_at": "…",
  "completed_at": null,
  "result": { "…": "summary of the decision" }
}
```

`result` is a summary. Internal agent text is not returned here; it stays in the owned goal audit endpoint.

## 6. Read the decision

`GET /api/v1/plm-events/{tracking_id}/decision` (agentic control plane, 8012)

Optional query parameter: `attempt_id` (UUID), used for a reassessment attempt.

**Authorization:** `GRAPH_READ_TOKEN`.

**Response `200`:**

```json
{
  "tracking_id": "plm-…",
  "decision": { "run_id": "…", "status": "…", "updated_at": "…", "completed_at": "…", "result": {} },
  "decision_case": {},
  "publication_summary": {}
}
```

## 7. Reassess a correction decision

`POST /api/v1/plm-events/{tracking_id}/decision/reassess?attempt_id={uuid}` (agentic control plane, 8012)

Starts a new decision attempt. It is only available for correction cases.

**Authorization:** `GRAPH_READ_TOKEN`.

**Response `202`:**

```json
{ "tracking_id": "plm-…", "attempt_id": "…", "decision": { "…": "same shape as section 5" } }
```

**Errors:** `422` if the case is not a correction case.

## 8. Internal call: decision evidence

The agentic service reads the evidence for a decision from the data pipeline:

`GET /api/v1/pipeline/speed/plm/events/{tracking_id}/decision-evidence`

This is an internal call. It is not for Windchill or for customers to call directly, and it uses `GRAPH_READ_TOKEN`. The endpoint is defined in `speed_router.py` under the `/pipeline/speed` prefix.

## Error summary

| Status | Where | Typical cause |
| --- | --- | --- |
| `403` | sections 1–4 with `AUTH_MODE=disabled` | Caller is not on loopback, or the local-auth switch is off |
| `404` | sections 1–4 | Source or event not found, or not owned by the caller |
| `409` | sections 1, 4 | Payload conflict, or correction required |
| `422` | sections 1–4, 7 | Validation failed |

## Request bodies for POST calls

| POST call | Body | What to send |
| --- | --- | --- |
| `/api/v1/pipeline/speed/plm/sources/{source_id}/events` | Yes, JSON | Required: `event_id`, `standard`, `occurred_at`, `object_id`, `revision`, `decision_question`, `records`. Optional: `change_id`, `issue_id`, `revision_uri`, `configuration_context`, `analytics_configuration_context`, `decision_type`, `decision_projection`. Unknown fields are rejected. |
| `/api/v1/pipeline/speed/plm/sources/{source_id}/file-events` | Yes, multipart form | Part `event` (the JSON above) and part `file` (non-empty). |
| `/api/v1/pipeline/speed/plm/sources/{source_id}/events/{tracking_id}/prepare` | Yes, JSON | `{"job_id": "…", "version": "x.y.z"}` |
| `/api/v1/plm-events/{tracking_id}/decision` | No | Nothing is read from the body; the tracking ID in the path is enough. |
| `/api/v1/plm-events/{tracking_id}/decision/reassess?attempt_id={uuid}` | No | `attempt_id` is a query parameter. |

The change-control and engineering-investigation POST calls have their own bodies, documented in their sections. Windchill MCP tools are MCP tool calls, not EIF API calls; see [WINDCHILL_MCP_INTEGRATION.md](../WINDCHILL_MCP_INTEGRATION.md).

## What is not implemented here

- The Windchill poller that reads changes and calls section 1 is built (`backend/windchill_mcp/poller.py`), but it refuses to run until the person's on-behalf-of token is implemented.
- EIF reads Windchill with `wc_query`. The outcome goes to an outbox folder; a Windchill job attaches it, or EIF attaches it with `wc_attach_file` when `WINDCHILL_ATTACH_ENABLED=true`. See [WINDCHILL_MCP_INTEGRATION.md](../WINDCHILL_MCP_INTEGRATION.md).
- The exact set of `status` values and the full `PLMDecisionProjection` model should be read from the source before building a client.
