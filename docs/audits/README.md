# Current validation and audit status







- [Ontology release versions](../ONTOLOGY_RELEASES.md): immutable family/version/predecessor records, declared change classification, concurrency control and artifact checks before publication. Declaration does not prove compatibility or authorize publication.



- [Governed mapping learning](../GOVERNED_LEARNING.md): receipt-bound human outcomes, explicit lesson review, revision-scoped advisory hints and revocation. Model training and automatic policy promotion remain unsupported.


Updated 2026-10-28. Current workspace branch: `codex/windows-setup-audit-fixes`. The working tree contains uncommitted fixes; the local installed application has been updated with backups. Customer-network and live-model qualification remain incomplete. This index is not a release certificate.

## Latest verification





- [Embedded semantic foundation and OWL-DL operation](../EMBEDDED_SEMANTIC_FOUNDATION.md): the later implementation adds versioned offline IDO/EIF resources, actual bounded HermiT execution and existing-agent tools. This supersedes earlier statements that the adapter was unimplemented; it does not close customer-network, live-model or standards-conformance qualification.


The following cleanup/LLM-consolidation sections describe the 2026-10-18 review, whose committed baseline was `3892cab` on `codex/ontology-bridge-stability`. Their counts and deployment statements are historical.

## Current cleanup

- Removed unreachable document-upload processing while retaining HTTP 410 compatibility responses.
- Retired direct-write ontology and standalone QIF worker entry points with migration guidance.
- Removed the unused duplicate XMI parser and session helper; active XMI ingestion remains covered by regressions.
- Retired estimated enrichment, Neo4j load, and post-load health results. Read-only RDF/SHACL validation is maintained in `backend/Services/ontology_validation_service.py`.
- Preserved meaningful mapping/quality regressions and compatibility routes still used by the UI. Compatibility routing remains hosted by the owning standalone service, rather than the aggregate server.
- Original retired material is preserved locally under the Git-ignored `external/excluded-review/2026-10-17-code-cleanup/` folder and in Git history.

Focused cleanup validation: **55 tests passed** across retirement behavior, real RDF validation, mapping integrity, document jobs, XMI parsing, service inventory, and standalone contract boundaries. These are local tests with isolated/mocked service boundaries. The broad metadata/taxonomy suite did not complete collection within the local 45-second attempt and is not counted as passing. No historical full-suite count below represents a new run of this working tree.

## LLM consolidation

Active agentic inference now uses one bounded LangChain Runnable for Companion summaries, tool proposals, ontology evidence review and capability probes. Prompt pairs use ChatPromptTemplate with literal policy/evidence values. Existing GraphRAG LangChain clients and service-owned authorization, persistence, receipts and MCP controls remain in place. The pinned agentic profiles already contain langchain-core; no new dependencies or package reductions were introduced.

Focused LLM/agent validation: **83 tests passed**, including exact APIM URLs/headers, structured/tool payload preservation, response limits, operation deadlines, split Unicode streams, citation buffering, prompt isolation and asynchronous model initialization. Tests use mocked upstream HTTP, not customer APIM. The previously failing merge/engineering fixtures now import real service implementations and use valid RDF/XML inputs instead of stripped imports and obsolete service doubles.

## Merge validation correction

Real-service regression testing exposed default SHACL checks targeting built-in vocabulary introduced by OWL-RL (for example owl:Thing), which incorrectly held valid merges for missing editorial metadata. Default targetClass rules now target submitted declarations before inference; custom/embedded SHACL targets and inferred OWL conflict checks remain unchanged. Missing labels on submitted classes still block application. Validation: **92 tests passed** (91 in the combined LLM/service regression run, plus the newly added custom-SHACL regression). This includes real subprocess merge preparation/validation, receipt reuse, concurrent preview retention, selective registry writes, authored-label rejection, retained conversion references, and custom-SHACL enforcement. PostgreSQL/HTTP boundaries remain isolated; this is not a full repository or live customer acceptance run.

## Semantic enrichment alignment (2026-10-18)

Shared read-only semantic inventory now aligns catalog statistics and graph kinds for OWL/RDFS classes, property categories, datatypes and explicitly/domain-typed individuals. Catalog statistics are stored in the existing PostgreSQL ontology_catalog JSONB registry with semantic_inventory_version=1; no relational DDL migration is required. The existing analytics-backfill API refreshes older inventories without approval/publication changes. Existing graph projections acquire updated kinds/rdf_types only after governed republication.

Taxonomy includes individual assertions and disconnected blank-node/axiom/rule structures; datatype ranges are distinct from class declarations. Cypher mapping accepts rdfs:Class and constrains RDF type targets to the same ontology. Public projection/search/traversal reads expose rdf_types; staged activation uses the same resource query.

SWRL-style rules retain all supporting fact IDs, accept full RDF type predicates and explicit namespaces, parse quoted separators, and enforce fact/atom/join/time/result limits. API inference runs off the event loop. Inverse-property previews are included in the request schema and UI. This remains a bounded application subset, not a complete SWRL/OWL-DL reasoner. Enrichment does not fabricate labels or axioms, or automatically execute imported RDF rules.

Validation: **78 backend tests passed in the latest combined run (36.05 seconds)**. The 3 UI tests passed in the preceding run; the follow-up changes affect backend parsing, fact conversion and backfill tests. Coverage includes real merge preparation/SHACL validation, an isolated authoritative registry persistence test, catalog analytics, scoped Cypher contracts, publication batching/staging, inverse API request validation, namespaces, quoted literal round trips and bounded SWRL joins. No live PostgreSQL or Neo4j server was contacted; database execution/customer acceptance remains required.

Follow-up verification: rule separators now ignore quoted arrows and reject multiple top-level separators. Rule HTTP APIs preserve zero-valued facts. A focused backfill regression verifies that existing approved records retain approval/provenance, receive the current semantic inventory, and produce no further changes on a second call. The registry is isolated in this test; maintenance-lock acquisition and live database behavior are not certified by it.

## Customer acceptance still required

Verify installation/update and PostgreSQL migration against existing customer data; large Neo4j publication and receipt reconciliation; Semantic Bridge merge and instance linking; real APIM/Ollama generation, streaming and tools; browser sessions and workflows; and shared-storage QIF failover before enabling replicas. Live customer services were unavailable to this local cleanup.

Use [installation](../../INSTALLATION.md) and [customer acceptance](../../deploy/infra/deployment/CUSTOMER_RELEASE.md) as operational authorities. See [test evidence guidance](../TESTING_AND_EVIDENCE.md) for provenance and [the document index](../DOCUMENT_INDEX.md) for references.

## Historical status retained below

<details>
<summary>October 9 baseline, findings and reported test counts — historical evidence</summary>

# Current validation and audit status

Updated 2026-10-09. Baseline: `cea9484` on `codex/semantic-bridge-release`. The working tree contains subsequent code and documentation fixes; they are not yet committed, pushed or deployed. This page is the status index. Other audits retain their dated findings and evidence.

## Verified locally

| Check | Latest result | Scope and limitation |
| --- | --- | --- |
| Full frontend Vitest suite | **265 tests passed in 61 files**, none failed or skipped | Current code; component/service mocks, not customer live APIs |
| Focused backend suite | **41 tests passed**, plus 5 passing subtests | Bridge jobs, Admin maintenance and audit regressions; isolated dependencies/mocks |
| Production frontend build | Passed | Local Vite build; large-chunk advisory remains |
| Markdown file-link check | Passed | Relative file targets; fenced code excluded; anchors/remote URLs not certified |
| `git diff --check` | Passed | Whitespace only |

Vitest JSON reports 71 suites because nested suites are counted separately; there are 61 result files. The earlier 261-test run preceded four new UI regressions and is superseded by this 265-test run. Focused runs overlap the full run and must not be added to its count.

The generated machine reports for 2026-10-09 were removed on 2026-10-10 at the user's request. The counts above are historical summaries and cannot be independently reproduced from retained run artifacts. [Testing and evidence guidance](../TESTING_AND_EVIDENCE.md) explains older deliverables and executable test cases.

## Current correction records

- [Agentic investigation stability review (2026-12-07)](agentic-investigation-stability-2026-12-07.md): 86 + 203 backend and 85 frontend mocked tests pass. Findings 1 to 4 (draft/confirm and double-decision races, a process-local JSON store, and a corrupt store file) are fixed with 6 regression tests; 13 investigation tests pass. Finding 6 (recommendation not stored) is open.

- [Windchill MCP integration audit (2026-12-07)](windchill-mcp-integration-2026-12-07.md): six Windchill source and test files, 57 mocked tests passing on HEAD `4ba358c` with a dirty tree. Findings 1, 2, 3, 4 and 6 fixed with regression tests (72 mocked tests pass); finding 5 is covered by the fix for finding 1. No live calls.





The Quality credential finding applies to standalone mounting as defense in depth. Earlier full-app review established that App/AppShell remounts page state when credentials change. Do not count it as a proven cross-user leak in normal shell use. The frontend review did not establish eight P1s or 50 P1s.

## Acceptance still required

1. Install the selected revision and approved dependencies on the target server; record build/startup evidence.
2. Verify PostgreSQL migrations, XML transaction/rollback, worker outage recovery and cross-process concurrency against isolated data.
3. Verify Neo4j publication, bridge receipts, reset reconciliation and concurrent reset/publication behavior.
4. Verify real APIM authentication and Ollama generation, chat and streaming individually. Nonstreaming chat does not establish streaming or tool calling.
5. Exercise live browser workflows, failure recovery, both themes, keyboard navigation, responsive tables and collapsed navigation.
6. Review customer-specific stored-secret cleanup/rotation and revoked-package download policy. No destructive cleanup or credential rotation was performed here.

Dependency locking exists at `backend/requirements-lock.txt`. Platform compatibility, vulnerability/license review and target-runtime validation remain release work. Multi-user project isolation and complete dimensional warehouse behavior remain outside these fixes.

## Documentation ownership

Use [INSTALLATION.md](../../INSTALLATION.md) for installation and [CUSTOMER_RELEASE.md](../../deploy/infra/deployment/CUSTOMER_RELEASE.md) for acceptance. The [document index](../DOCUMENT_INDEX.md) locates architecture references, demo scripts and dated audits. Historical logs/navigation reports remain preserved; mocked services and incomplete revision provenance prevent treating them as current live acceptance.

</details>

- [Windchill process coverage audit](windchill-process-coverage-2026-12-10.md): five-stage CAPA/change process against live Windchill; stage 3 works, stage 1 agent works but is not state-triggered, stage 2 partial, stages 4-5 missing; parts and documents page at 25 and EIF does not page; CAPA checkpoint lost on restart fixed; 137 Windchill tests passed.
- [Windchill escape point and BOM audit](windchill-escape-point-and-bom-2026-12-10.md): edited-change re-read, escape point propose/confirm/write, batched whole-BOM read; 2 findings fixed (agent ignored confirmed escape point; failed CAPA write not retried); 224 targeted tests passed; full suites and live write not run.
- [Decision flow, agent memory and ODS investigation audit](agent-memory-and-ods-investigation-2026-12-08.md): decision goal runner proposals are not checked against the offered action list; long-term bridge memory is written to Neo4j but read from PostgreSQL, so mappings are never reused; ODS investigation falls back to synthetic demo data; recommendation gate raises on malformed evidence; 47 related tests passed.
- [Customer deployment audit](customer-deployment-audit-2026-12-08.md): pre-delivery audit on `EIF` commits `be81580`–`4d51d31`; full backend (3980 passed) and frontend (1299 passed) suites on final code; not ready for delivery until token rotation, docs exposure, Windchill settings and target-server release gates are closed.
- [Admin data sources review](data-sources-admin-2026-12-07.md): static review of REST, connector and OSLC source panels and routes; 27 UI and 164 backend tests passed; no live browser pass.
- [Windchill EIF attribute write-back audit](windchill-attribute-writeback-2026-12-10.md): live Windchill rules (enumeration status, 500-character text, reserved change writes); EIF's own write no longer restarts change events; refused writes stop after 3 attempts; 63 related tests passed.
- [Change journey functional audit](change-journey-functional-audit-2026-12-10.md): functional-consultant walk-through of issue → change request → impact → approval → change order; 12 findings (5 high) and a target journey with one change workspace and structured forms; no code changed.
- [Decision ontology audit (2026-12-12)](decision-ontology-2026-12-12.md): valid and consistent, but no Windchill change can pass its gate, the 00009 recommendation did not use it, and the projection states links nobody recorded. 12 findings; the misleading "verified" label (D2) is fixed.
- [Customer release 3ba4fc7](customer-release-3ba4fc7-2026-12-11.md): ZIP SHA-256 991d808d…; full backend 4,101 passed (1 local-data failure), frontend 1,315 passed; live Windchill CR 10015–10017 checks; not installed on a clean machine.
- [Agent reliability audit 2026-12-12](agent-reliability-2026-12-12.md): silent failures, lifecycle logs, configurable Windchill states, acceptance check.
- [Release readiness 2026-12-13](release-readiness-2026-12-13.md): SysML import, KPI assistant, Memory insights; ZIP 3a492af; backend 4,272 and frontend 1,345 passed; not installed on a clean machine.
- [Unused code removal 2026-12-13](unused-code-removal-2026-12-13.md): old single-process host and unreached backend files removed; browser contract 274/274.
- [Engineering investigation sources 2026-12-13](engineering-investigation-sources-2026-12-13.md): the list reads Windchill results, quality records and the published graph; no built-in cases.
- [Windchill review wording 2026-12-13](windchill-review-wording-2026-12-13.md): a reviewer is named only after a real review; the poller corrects the sentence in earlier records once.
- [Installation and settings audit 2026-12-13](installation-settings-audit-2026-12-13.md): every setting explained from one source, values collected and checked as installation steps, first-install database fault corrected.
- [Windchill report wording 2026-12-14](windchill-report-wording-2026-12-14.md): PDF reports open with the conclusion, name parts and products, and say when an approval was automatic.
