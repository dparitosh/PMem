# Windchill EIF attribute write-back: audit (2026-12-10)

Scope: `backend/windchill_mcp/attribute_sync.py`, `contract.eif_attributes_update` / `change_reservation` / `last_modified`,
the orchestrator and poller hooks, and the structured outcome PDF (`outcome_pdf.py`). Commits 4f48070, a398ff4, a36ba1e
and the clean-up in this audit.

## Live checks (Windchill, 2026-12-10)

| Check | Result |
|---|---|
| EIF attributes exist on CAPA and change request | Yes. CAPA summary is spelled `EIF_INV_SUMMAY` in Windchill |
| `EIF_STATUS` type | Enumeration: sent as `{"Value": ...}`. Accepted: PENDING, FAILED, COMPLETED_INVESTIGATION, COMPLETED_RCA (CAPA), COMPLETED_IMPACT (change). `COMPLETED_SOLUTION` refused |
| Text length | 500 characters for every EIF text attribute |
| Change request write | Needs its subtype (`@odata.type`, e.g. `#PTC.ChangeMgmt.REQUEST`) and a reservation (Reserve, PATCH, UndoReservation) |
| Live result | CAPA 0000000004, 0000000005, 0000000008, 0000010010: COMPLETED_RCA. Changes 00009, 00010, 00011, CR-IM-0001, CR-IM-0002: PENDING (await Change Control) |
| Stability | Two consecutive cycles with no repeated writes and no new change events |

## Findings and fixes

| # | Finding | Severity | Fix |
|---|---|---|---|
| 1 | EIF's own write bumped LastModified; the poller opened new change events (00009, 00011, CR-IM-0001 at 18:44) and the orchestrator re-ran agents | High | Fixed in a398ff4: LastModified after the write kept in `eif_writes`; `poller.own_write` skips it for change discovery and the CAPA edit scan; the orchestrator treats it as no edit |
| 2 | A permanently refused write was retried every cycle (log noise, Windchill load) | Medium | Fixed: at most 3 attempts per value set (`eif_attribute_failures`), then `gave_up` until the agent result changes |
| 3 | A failed release (UndoReservation) could raise and hide the write result, and was only a warning | Medium | Fixed: release errors are caught and logged as errors (a person must release the change) |
| 4 | Agent retry limit hard-coded as 3 | Low | `MAX_ATTEMPTS` constant |
| 5 | Unused parameter, circular import for the timestamp, `__import__` in the PDF | Low | Removed |
| 7 | Earlier summary text stayed beside FAILED/PENDING after a COMPLETED write | Medium | Fixed: the text attributes are cleared (null) in the same write |
| 8 | Poll cycle errors logged by type only (19:17 MappingError not diagnosable) | Low | Mapping errors now logged with their message (change number and missing field; no secrets) |
| 9 | At 19:39 Windchill refused COMPLETED_RCA on new CAPA 0000010011; the CAPA enumeration now accepts PENDING, FAILED, COMPLETED_INVESTIGATION (COMPLETED_RCA, COMPLETED_SOLUTION, COMPLETED_IMPACT, COMPLETED refused; earlier CAPAs keep COMPLETED_RCA as a legacy value) | High | Completed status is a setting (`WINDCHILL_EIF_RCA_STATUS`, `WINDCHILL_EIF_SOLUTION_STATUS`); set to COMPLETED_INVESTIGATION here until the Windchill team confirms the list |
| 10 | Windchill team sequence: attributes, then attachment, then COMPLETED_INVESTIGATION / COMPLETED_IMPLEMENTATION / COMPLETED_IMPACT | Change | Implemented: RCA and solution PDF reports on the CAPA (`capa_reports.py`), change outcome PDF on the change; resumable steps |
| 11 | Code review: EIF's own writes forgotten on restart (state dropped `eif_writes`) and missed when Windchill updates LastModified after an attachment | High | `eif_writes` kept; own-write check also compares the record content fingerprint |
| 12 | Code review: an unexpected error in the agent steps stopped the poller | High | Agent steps and each record caught and logged; the next cycle retries |
| 13 | Code review: report attachments ignored `WINDCHILL_ATTACH_ENABLED` | High | Attachments only with the flag; without it the outcome attributes are written and the status stays PENDING |
| 14 | Code review: missing outcome PDF blocked COMPLETED_IMPACT; paging could loop; text limit counted characters; Windchill Ai* fields counted as edits | Medium | PDF rendered from the JSON when missing; paging bounded and stops on an empty or repeated page; text cut at 500 UTF-8 bytes; Ai* fields left out of the fingerprint |
| 6 | Probe writes on CAPA 0000000008 while finding the limits re-ran its RCA | Info | Accepted draft now written; no further probes |

## Open points

- Ask the Windchill team to fix the `EIF_INV_SUMMAY` spelling; EIF must then change with it.
- Results are approved under `CreatedBy` (today "Site, Administrator"); there is no Owner field on these types.
- PDFs attached before a36ba1e keep the old layout.

## Tests

`test_windchill_attribute_sync.py`, `test_outcome_pdf.py`, orchestrator, auto-pull, escape-point and event-sync suites: 81 passed.

## Follow-up (2026-12-10, evening)

| # | Finding | Fix |
|---|---|---|
| 15 | Changing the content-fingerprint definition (6063cd2 excluded Windchill's `Ai*` fields) made every finished CAPA look edited once: CAPAs 0000000001, 0000000004 and 0000000005 re-ran on the next cycle. | `FINGERPRINT_VERSION` in the orchestrator: fingerprints stored under an older definition are adopted without a run. Bump it whenever `NOT_CONTENT` or `content_fingerprint` changes. |
| 16 | A Windchill read failure (timeout, HTTP 5xx) during evidence collection was reported as "record not found" (HTTP 404) and counted as a failed attempt; three cycles of outage would stop the agent for that record. | The record read raises `SourceUnavailable`; the routes answer 503; the orchestrator records `waiting` (no attempt used) and retries next cycle. |
