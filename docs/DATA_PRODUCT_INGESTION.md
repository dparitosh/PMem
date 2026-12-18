# Ingestion and data-product lifecycle

Reviewed against the current checkout on 2026-10-15. This is the navigation and
implementation-status reference for heterogeneous ingestion, semantic publication
and PostgreSQL analytics. It does not certify a customer deployment.

## User journey

1. **Import:** select a supported source profile and retain its original artifact.
2. **Data Flow:** select an approved job definition, supply inputs matching its
   contract, and follow the retained run ID, validation results and rejected records.
3. **Ontology Junction / Semantic Bridge:** select the applicable ontology and
   inspect mappings or linking/merge recommendations when semantic alignment is needed.
4. **Publish semantic output:** publish an eligible accepted semantic run through
   the CEIM boundary. Graph publication and product publication are separate actions.
5. **Data Products:** select retained evidence, complete product identity, version,
   owner, steward, classification and approved semantic-release references; preview
   and publish the package.
6. **Data Catalog:** verify the governed product version and catalog-registration
   status. A catalog retry reconciles registration; it must not rerun ingestion.

A completed processing job is not automatically a published product. A registered
ontology is not proof of an RDF publication or a PostgreSQL instance load.

## Processing paths and current coverage

| Path | Existing implementation | Boundary / remaining work |
| --- | --- | --- |
| Engineering structured sources | Supported engineering parsers and CEIM mapping packs; `normalize-ceim` and `validate-semantic-batch` jobs | Select a supported source profile and mapping; an arbitrary XML or JSON shape has no automatic business meaning. |
| JSON / XML business records | One mapping for both formats ([`record_mapping.py`](../backend/ingestion_service/record_mapping.py)): typed records, named links, then the tracked import and Semantic Bridge | Opt-in: choose **JSON or XML records with links** on Import. Records need an identifier. Not connected to the PostgreSQL ODS yet. Files in an engineering standard keep their own parser. |
| CSV / XLSX | Tabular ingestion parses CSV and the active XLSX worksheet | Not connected to the XSD/XML PostgreSQL materializer. An approved tabular-to-ODS mapping/loading contract remains needed. Legacy XLS is rejected. |
| Unstructured evidence | `validate-unstructured-evidence`, `enrich-document-evidence`, `normalize-unstructured-ceim`; fixed document-evidence workflow | Retained evidence and proposals enter semantic validation. This does not mean arbitrary documents, OCR inputs or formats are supported by every extractor. |
| XSD / XML ODS | `xml-analytics-materialize` validates a retained XSD closure and XML, then commits structural PostgreSQL records and a load receipt | Supported XSD projection only; unsupported constructs fail validation. This is not a universal JSON/CSV/XLSX loader. |
| Data mart | Explicit fact and immutable natural-key dimension views over the XML ODS | Requires business keys, grain and measures. Cross-entity joins, conformed surrogate dimensions and SCD policies are not implemented here. |
| RDF processing | `rdf-quality-statistics`, `rdf-deduplicate-serialize`; governed graph publication | RDF processing evidence and graph publication receipts are distinct from loading relational facts. |
| Database/API/event acquisition | Configured service adapters and a governed speed-path boundary | Generic database CDC, arbitrary REST acquisition and production streaming readiness must not be inferred from the job catalog. Each source needs a tested adapter and checkpoint policy. |

The executable job list is owned by
[`handlers.py`](../backend/data_pipeline_service/handlers.py). Not every proposed
job name in an older architecture document is an executable handler.

### JSON and XML record mapping

The file is read into one tree, so the same mapping gives the same result for
JSON and XML. Detection proposes the mapping: every object with an identifier
(`id`, `uid`, `uuid`, `identifier` or `number`) is a record, nesting gives a
`has_<name>` link, and an `_id`, `_ids`, `_ref` or `_refs` field whose values
are all known identifiers gives a reference link.

- `POST /source-profiles/detect` shows the proposed mapping, record counts and
  unresolved links. It saves and loads nothing.
- `POST /source-profiles` saves a reviewed mapping under `mapping.records`.
- `POST /import/upload` takes `source_mapping`: `detect` or a saved profile ID.
  The exact mapping and a digest of the links are part of the reviewed change.

Two different records with one identifier stop the import. A link whose target
is missing is reported, never invented. XML values stay text, so a JSON number
and the same XML value are different values. The Import page offers detection
only; saved mappings are selected through the API.

## Storage responsibilities

| Store | Responsibility |
| --- | --- |
| Artifact storage | Original source bytes, extracted evidence, serialized RDF, reports and immutable outputs. |
| PostgreSQL application schema (`eif` by default) | Definitions, run manifests, approvals, catalog/product records and operational state. Registry namespaces are not separate SQL schemas. |
| PostgreSQL `eif_analytics_<digest>` or configured project prefix | One versioned schema per XSD closure and prefix: entity/link tables, `source_documents`, and configured business views. |
| Neo4j | Governed semantic graph resources, relationships and publication evidence. No SQL schema is created for RDF. |
| Product package storage | Immutable artifact package and manifest; product publication does not automatically export all ODS rows or the Neo4j database. |

Two PostgreSQL schemas is the default example for one materialized XSD model,
not a fixed deployment-wide count. More distinct XSD closures/prefixes create
additional analytics schemas. Tables can share names across different schemas.

## Product evidence and publication

| Evidence source | Product classification | What it demonstrates |
| --- | --- | --- |
| Schema conversion | `schema-design-evidence` | Retained schema, conversion and analytics profile; not populated business facts. |
| Registered ontology | `ontology-evidence` | Retained ontology evidence and lineage; verify graph publication separately. |
| Completed processing / XML load run | `pipeline-evidence` | Retained outputs, quality and source/run lineage; XML receipt identifies the committed ODS projection. |

The UI draft helpers preserve these distinctions. Existing product kinds must
not be relabeled as a complete analytical warehouse or live dataset subscription.

The existing service operations are:

- `POST /api/v1/data-products/preview` — inspect the proposed package.
- `POST /api/v1/data-products/publish` — approved, versioned package publication.
- `GET /api/v1/data-products/{product_version}/manifest` and `/download` — inspect
  retained package content.
- `POST /api/v1/data-products/{product_version}/retry-catalog` — reconcile catalog registration.
- `POST /api/v1/data-products/{product_version}/revoke` — governed revocation.

Publication requires an authenticated approval identity, applicable credentials,
retained artifacts and an approved semantic release. Agents can recommend actions;
they do not grant themselves publication authority.

## Failure and recovery

- Preserve the run ID and source identities after timeout or response loss. Inspect
  the retained outcome before retrying writes.
- XML ODS commit with `evidence_status=pending` means data was committed but
  packaging evidence is unavailable. Rebuild it through
  `POST /api/v1/pipeline/jobs/runs/{run_id}/reconcile-analytics`; do not reload XML.
- Product packaging remains blocked while evidence is pending.
- Graph publication, ODS commit, product publication and catalog registration each
  have their own retained outcome. Success at one boundary does not prove the others.
- Raw bytes, approvals and logs have different retention rules; cache cleanup is
  not permission to delete source evidence.

## Implementation sequence for remaining ingestion coverage

1. Reuse the existing artifact store, job registry, execution worker, approval,
   quality and product services; avoid a parallel ingestion framework.
2. Define a versioned tabular/JSON staging contract with source identities,
   explicit types, keys, null handling, rejects and schema revision.
3. Add adapter-specific jobs and a PostgreSQL loader using that contract, bounded
   batches, atomic commits and recoverable receipts. Preserve the XML contract.
4. Return retained evidence drafts through the existing product lifecycle.
5. Add source-specific database/API acquisition only with checkpoint, pagination,
   idempotency and failure-recovery acceptance tests.
6. Test source → retained run → optional ODS/graph output → product → catalog,
   including duplicate inputs, response loss, expired sessions and downstream outages.

Steps above describe remaining implementation, not features delivered by this document.

## Reviewed imports as reporting tables

An import whose records have published ontology class links is offered in
**Data Products > Prepare data** as a published graph source named
"Imported records". The existing snapshot, preparation and reporting-table jobs
then fill the `eif_analytics_profile_*` and `eif_analytics_fact_kpi` tables; no
separate loader exists. Links and values use the ontology property of the same
name, otherwise `urn:pmem:source:<name>`. `config/analytics-profiles/engineering-change-decision.json`
is the profile for change decisions. A count KPI may add
`where: {property_iri, equals}` to count records with one recorded value.

The source **EIF approvals and agent runs** uses the same route for change
requests, decisions, agent runs, tool calls and processing jobs. Use
`eif-approvals.json` and `eif-agent-runs.json` from `config/analytics-profiles`.
A snapshot covers records up to the time the source list was loaded; take a new
one to refresh the tables. Questions, answers, reasons, prompts and model names
are not read. Windchill cause, solution and summary results keep only the latest
result per record and have no run time.

## Prepare the KPI reports

The installer approves the three workflows used here. In **Data Products > Prepare data**:

1. Choose **Refresh published and registered sources** and select the source, for
   example **EIF approvals and agent runs**.
2. Choose **Create registered snapshot with worker**. Add its details and
   **Register source draft**; the named owner approves it.
3. Choose **Prepare semantic records with worker**.
4. Under **Industry analytics profile**, create a profile model version from a file in
   `config/analytics-profiles`. Another person can review it; approve it.
5. Run the reporting-table workflow. The report appears in **KPIs and trends**.

The source **Windchill changes, parts and CAPAs** works the same way, with the profile
`windchill-changes-quality.json`. It holds the Windchill changes EIF received (state, EIF stage,
affected parts), their parts and BOM, and the CAPAs the process agents work on (state, owner).
Windchill stays the system of record.

## Scheduled refresh

Do the steps above once per source, so a person approves its reporting model. After that,
`EIF_REPORT_REFRESH_ENABLED=true` refreshes the reports listed in `config/report-refresh.json`
on their timetable (`interval_hours`, default 24):

1. A new snapshot of the source, by the approved snapshot workflow.
2. Its records are prepared as a new dataset.
3. The approved model with the configured `model_name` is carried to the new dataset. This is
   allowed only when its name, version and definition are identical; the record shows the
   original approver. A changed definition is a new version and needs a person's approval.
4. The reporting-table workflow fills the tables; **KPIs and trends** shows the new snapshot.

Each step is an ordinary run in Data Flow. A failed step waits for the next interval. Without an
approved model the refresh stops at step 3 and says so. `GET /api/v1/pipeline/semantic/refreshes`
shows each refresh, its current step and its last completed run. Sources with a time stamp
(Windchill, EIF approvals) can be refreshed this way; imported records are refreshed by importing again.

## History of tracked properties

A profile can list, under `history`, the dimension properties whose changes are kept: its
`source` and a `track` list of `{role, property_iri}`. The role gives the ontology class; the
property is an ontology property on it. Nothing in the code names a record type or field.
`windchill-changes-quality.json` tracks change state, CAPA state and CAPA owner.

With `ANALYTICS_HISTORY_ENABLED=true` the data-pipeline supervisor loads, every
`ANALYTICS_HISTORY_MINUTES`, only what the source received since its last load (migration 022):

- `eif_history_observation`: one value per entity, property and source event; a repeated event is stored once.
- `eif_history_version`: versions of each entity (valid from and to), a type 2 slowly changing dimension.
- `eif_history_value_change`: each change of a tracked value, with its old and new value.

Versions and changes are rebuilt per entity in the order things happened, so a late event lands
in the right place. Entity and class IRIs are the snapshot's, so history joins the reporting rows.
`GET /api/v1/pipeline/semantic/history/values?class_iri=&property_iri=&at=` gives the entities per
value at a moment (the backlog on a past date) and the time spent in each value;
`/history/entity?entity_iri=` gives one entity's versions. A value counts from when EIF observed
it; the source system holds the exact record. A new source needs an adapter in
`analytics_history.SOURCES`.

## KPIs, history and the KPI Decision Assistant

**Data Products > KPIs and trends** charts the newest approved snapshot of each
reporting model. `GET /api/v1/pipeline/semantic/marts/{mart_id}/report` returns its
KPIs, daily history, breakdowns and the KPI values of earlier snapshots. Daily
history applies each KPI's approved definition to the records of one UTC day. It
groups current values by that day; it is not the status the record had on that day.
A record type without a day field has a total only. Change between snapshots appears
after the same model is prepared a second time.

`POST /api/v1/kpi-answers` answers a question. Metrics that share no subject with the
question are refused before the language model is called. The model then only selects
from the remaining metric names; names, figures and dates are copied from the report.
A record number missing from the reports is refused. Without the language model,
metrics are matched by words and the answer says so. The question is not stored in
telemetry. Set `OLLAMA_KEEP_ALIVE` to avoid a slow first answer after a pause.

## Related references

- [Current sequence](CURRENT_ARCHITECTURE_SEQUENCE.md)
- [Pipeline design and historical roadmap](SEMANTIC_INTEGRATION_LAMBDA_PIPELINE.md)
- [Installation and XML analytics operation](../INSTALLATION.md)
- [PostgreSQL control-plane relations](../deploy/infra/postgres/SCHEMA.md)
- [Test evidence and release limitations](TESTING_AND_EVIDENCE.md)
