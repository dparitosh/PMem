# Windchill ontology orchestration: alignment with the EIF architecture

Date: 2026-12-17. Branch `EIF`.

**Scope.** This audit covers three requests:
- Windchill data kept in PostgreSQL.
- The Windchill ontology created and updated from that data, with every concept assigned to a domain.
- The Windchill ontology merged with the CEIM decision ontology.

**References.** The audit checks the work against:
- `docs/SEMANTIC_GOVERNANCE_CONTRACT.md`
- `docs/ONTOLOGY_RELEASES.md`
- `docs/ONTOLOGY_ORCHESTRATOR_AGENT_INTEGRATION.md`
- the service boundaries in `docs/component-breakdown-by-folder-service.md`
- the ontology stack review, `ontology-stack-alignment-review-2026-12-17.md`

This document reports evidence; it is not a release certificate.

## What exists today

| Item | State | Evidence |
|---|---|---|
| Windchill changes, parts and BOM in PostgreSQL | **Yes** | `speed_path_events` (49 Windchill events). Content is in the artifact store (`artifact_id`), and lineage is in `speed_path_reconciliations`. |
| Ontology catalog in PostgreSQL | **Yes** | `ontology_catalog`, plus releases in `ontology_releases_v1` |
| Orchestrated merge preview (`a795225`) | Committed and pushed, **off** | `poller.ontology_merge` calls `POST /api/v1/ontologies/merges/preview`. |
| Merge partners | **Not as requested** | The default pairs Teamcenter PLMXML AP242 with Windchill AP242. The CEIM decision ontology is not included. |
| Windchill ontology built from data | **No** | Three drafts from 15 Dec were registered by the engineering workflow from a fixed mapping (`ontology_mapper_service.py`). The polled data never updates them. |
| Domain of each Windchill concept | **Partly** | The current ontology aligns Part, PartVersion, Occurrence and Document to AP242. ChangeRequest, the attributes, and the affected-object and BOM-usage links are missing. |
| Windchill data as OSLC resources | **No** | Ingestion creates a change-feed notice and an evidence record (`retain_native_change`). It does not create `oslc_cm:ChangeRequest`, and parts, BOM, CAPA and decisions have no OSLC representation. Reported separately as the next step. |

**Data found in PostgreSQL** (all 49 Windchill events):

| Kind | Name | Detail |
|---|---|---|
| Type | `ChangeRequest` | name, state |
| Type | `Part` | name, part_number, revision, state, view |
| Type | `Document` | name, revision |
| Link | `AffectedObject` | change request to part or document |
| Link | `PartUse` | BOM usage |

## Alignment check

**Aligned**

1. **Draft-only registration.** The governance contract says ontology releases are registered as draft assets, and a steward reviews and approves them.
   - The merge step only creates a preview; applying it stays with a person.
   - The planned refresh registers a draft only, and never approves, publishes or declares a release. It uses the same `POST /ontologies/register` call as `eif_platform/ontology_upgrade.py`.
2. **Merge goes through the governed merge service.** `merge_service.py` previews are recorded as native change requests with a change-feed notice (`merge_change.py` → `retain_merge_change`). They therefore appear in Change Control and OSLC with no new path.
3. **No hardcoding.** Families, domains and matches come from configuration: `WINDCHILL_ONTOLOGY_MERGE_FAMILIES` and `config/windchill-ontology.json`. The settings live in `config/settings-catalog.txt`.
4. **Release lineage stays human.** `ONTOLOGY_RELEASES.md` requires an approver identity for a release declaration, so the orchestration must not declare releases. It does not.
5. **Ontology stack.** New drafts use the prefix `windchill_ap242_product_alignment`, so the stack files them under "Windchill to AP242 product alignment" in layer 3. Existing namespace IRIs (`IAE-depo.com`, `depo.example.org`) are kept because they are stored identifiers.

**Not aligned, needs correction before enabling**

| # | Finding | Why it matters | Correction |
|---|---|---|---|
| A1 | The refresh draft (`windchill_mcp/ontology_refresh.py`, uncommitted) reads `speed_path_events` and the artifact store **directly**. | Those belong to the data-pipeline service. The architecture keeps cross-service access behind service APIs (compare `ingestion_service/bridge_source.py`, "accessed through its private peer API"). | Read through the data-pipeline API. `GET /api/v1/pipeline/speed/events` lists events, but it returns no record content, so a bounded read of an event's records is needed from the owning service. The alternative is for the poller to record types and attributes as it submits them, since it produces these records. |
| A2 | The engineering workflow runs **policy evaluation and the quality gate** before it registers an ontology. The planned refresh does not. | An orchestrated draft would skip checks that a hand import passes. | Call the same `POST /ontologies/policies/evaluate` and `POST /ontologies/quality-gate` before `register`, as `ingestion_service/engineering_workflow.py` does. |
| A3 | The merge default does not include the **CEIM decision ontology**. | This is the requested merge. | Default the families to "Windchill to AP242 product alignment" and "Decision ontology", configurable as before. |
| A4 | `merge_sources` takes the stack's *current* version (approved first). | A newer Windchill draft would be ignored while an older approved one exists. | Choose the newest non-merge version by `created_at`, and say so in the setting text. |
| A5 | Domain assignment is written as `dc:subject` text. | No domain registry API exists in the app (none was found), so text is the only option today. | Keep it, and use the domain names from the config file. Mark unmapped types and attributes `unassigned` and log them; never infer them. |
| A6 | Instance linking is not orchestrated. | `instance.link` works only on upload import tasks; the decision was to link later. | No change now. Recorded as the follow-up "adapt linking to ingested records". |

## Domains used

| Windchill concept | Domain | Match |
|---|---|---|
| Part, PartVersion, Occurrence | product (AP242) | `ap242:Part`, `ap242:PartVersion`, `ap242:Occurrence` (exact) |
| Document, CADDocument | product (AP242) | `ap242:Document` (close) |
| `PartUse` (BOM line) | product (AP242) | `ap242:hasOccurrence` (close) |
| ChangeRequest | change (CEIM decision) | `ceim:Change` (close) |
| `AffectedObject` | change (CEIM decision) | `dec:affectedRevision` (close) |
| Attributes: name, part_number, revision, state, view | product (AP242) | `ap242:name`, `externalId`, `versionId`, `lifecycleState`, `PartView` |

## Corrections applied (same day)

| # | Done |
|---|---|
| A1 | The refresh no longer reads data-pipeline storage. `event_sync.submit_changes` reports the types, attributes and links of each record it sends (`SubmitResult.concepts`), and the poller keeps them in its state (`ontology_refresh.remember`). Changes sent before this step get a one-time read-only backfill: the same Windchill read and mapping with `map_only=True`, nothing posted. |
| A2 | Before `register`, the refresh calls `POST /ontologies/policies/evaluate` and `POST /ontologies/quality-gate` with the payloads the engineering workflow uses. Both results are stored in the draft's metadata. |
| A3 | The default merge partners are "Windchill to AP242 product alignment" and "Decision ontology". |
| A4 | `merge_sources` takes the newest non-merge version by `created_at`. |

**Settings** (in `config/settings-catalog.txt`; the settings guide is regenerated):
- `WINDCHILL_ONTOLOGY_REFRESH_ENABLED`, default false
- `WINDCHILL_ONTOLOGY_CONFIG`, default `config/windchill-ontology.json`
- `WINDCHILL_ONTOLOGY_MERGE_ENABLED`, default false

**Checks:**
- 353 Windchill, orchestrator and settings tests passed, including the new tests in `backend/tests/test_windchill_ontology_refresh.py`.
- One live run used an in-memory copy of the poller state, so the live state file was not written. It found:
  - types: ChangeRequest (name, state), Part (name, part_number, revision, state, view) and Document (name, revision)
  - links: AffectedObject and PartUse
  - nothing unassigned
- That run registered the draft `windchill_ap242_product_alignment_1a9723b49d5e44c1`.
- It created merge preview `697ca94f417e44cb9b6cdffcd6fbd790` with `ceim_decision_1_1_19f0895701064d53`.
- Nothing was approved, published or applied.

**Still open:**
- Turn the two settings on in `.env.local`, which the operator edits.
- A6, instance linking.
- The OSLC representation of Windchill changes, parts, BOM, CAPAs and decisions.

## OSLC representation of Windchill data (same day)

**Correction to the earlier review.** EIF's event-processing changes (`event_changes`) already are `oslc_cm:ChangeRequest` in Change Control. The earlier statement read only the fallback line in `change_control.py`.

What was missing is the Windchill change itself:
- its number, title and state
- its affected parts and BOM
- its domain

Only the EIF processing batch that carried it was visible.

**Applied.** It follows the existing Change Control pattern: central, read-only, and reading each owner's retained records.
- **New source:** Change Control has a new source, `plm_changes` (`backend/oslc_service/plm_changes.py`). It lists the Windchill events retained in `speed_path_events`.
- **Resource type:** each event is an `oslc_cm:ChangeRequest`, also typed with its Windchill ontology class `wc:ChangeRequest` (from `config/windchill-ontology.json`).
- **Properties and links:**
  - `oslc_cm:status` is the Windchill state, and `dcterms:subject` lists the affected parts.
  - The evidence includes the BOM line count and the reconciliation.
  - `oslc_cm:relatedChangeRequest` links to the change's decision evidence.
- **Read-only:** no actions are offered, and Windchill stays the system of record.
- **Where it is served:**
  - `/oslc/change-control/records?source=plm_changes`
  - `/oslc/change-control/records/plm_changes/{event_id}`

**Checks:**
- 225 OSLC and Change Control tests passed, plus 3 new tests in `backend/tests/test_oslc_plm_changes.py`.
- Against the live store, 49 Windchill events were listed, 0 unrecognised.

**Still open**

| # | Gap | Note |
|---|---|---|
| O1 | One resource per *received version* of a change, not per change | 49 events cover 19 changes. A per-change resource needs a "latest event per change" rule. |
| O2 | Parts and BOM lines are literals and counts, not OSLC resources | They need an Asset Management (`oslc_am:Resource`) source for parts, linked by `oslc_cm:affects…`. |
| O3 | CAPAs and nonconformances have no OSLC resource | Their EIF copies are poller state and outbox files, not a PostgreSQL registry. They need retaining first, through the owning service. |
| O4 | Decision records and learning reports | Decision evidence is linked. The outcome documents (`eif-windchill-outcome-v1`) are outbox files; learning reports are in `windchill_summary_reports` but not yet a Change Control source. |
| O5 | Change feed | New Windchill changes do not yet emit a change-feed entry of their own; they appear through the event-processing change. |
