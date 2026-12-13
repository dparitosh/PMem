# MBSE governed imports

Create a draft in Change Control, or call `POST /api/v1/import/changes`.
Attach the model to the draft using `POST /api/v1/import/changes/{change_id}/governed-source`
with the approved `job_id` and `job_version`. The compatibility route
`POST /api/v1/governed-import` also stages the file when supplied its `change_id`.
Use `INGESTION_WRITE_TOKEN` for staging and submission. Submit the request through
`POST /api/v1/import/{change_id}/change/submit`, then review, authorize and run the
CO in Change Control.

* SysML v1: use `profile=sysml-v1` with XMI. `.xmi` selects this profile automatically.
  On the Import page choose **Import instance graph** and the source format
  **SysML model**; otherwise an `.xmi` file opens ontology registration. An approved
  `semantic-source-validation` version must list `sysml-v1` in its allowed standards;
  the installer provides version 1.2.0, which does.
  The request has two approvals: source processing, then **Publication** of the checked
  records with an approved semantic release. Each model gets its own graph scope, so a
  load replaces nothing unless **Replace graph scope** is filled in. Find the records with
  **Graph Explorer** search; its ontology list does not include loaded models.
* SysML v2: use `profile=sysml-v2` with a JSON array of repository elements, or
  `{ "elements": [...] }`. Generic JSON requires the explicit profile.

Both adapters normalize into CEIM using versioned mapping packs and retain the
source artifact through the existing governed job path. They do not write the graph.
Element IDs, names, original attributes and type names are retained. Requirements
are canonical requirements; other model elements currently use Resource with their
original model type retained. Containment and source/target trace links are mapped.
In SysML v1, specialised requirements (for example `functionalRequirement`) are also
canonical requirements; their text and number are stored as `requirementText` and
`identifier`. A stereotype describes its base element and is not a separate record.
Refine and allocate links are trace links with their source type in the mapping provenance.
Duplicate IDs and unresolved extracted links reject the import.

This is initial model interchange support, not full SysML language conformance.
SysML v2 textual syntax (`.sysml`) and incremental synchronization remain pending.
Port typing, behavior semantics and complete vendor profile coverage
require further mapping and representative customer model acceptance tests.

ReqIF now resolves nested SOURCE/TARGET references, retains the VALUES XML, and
maps specification hierarchy. Typed attribute interpretation remains pending.

## Repository commit import

The ingestion service exposes `POST /api/v1/sysml-v2/import-commit`.
Configure `SYSML_V2_API_ENABLED=true`, `SYSML_V2_API_BASE_URL`,
`SYSML_V2_PROJECT_ID`, `SYSML_V2_COMMIT_ID`, and the repository credential
`SYSML_V2_API_TOKEN`. Use `INGESTION_WRITE_TOKEN` and supply the draft
`change_id` with optional `job_id`, `job_version` and `configuration_id`.
The repository snapshot is staged for review. Execute it through the authorized CO.

The connector reads `/projects/{projectId}/commits/{commitId}/elements`, follows
Link pagination only within the same commit endpoint, and rejects cycles and
oversized results. The retained snapshot includes project and commit identifiers.
This is a full commit snapshot, not incremental synchronization or deletion replay.
Pagination and credential isolation are tested with HTTP mocks; live repository
acceptance remains outstanding. Legacy aggregate-server readiness routes are separate.
