# Engineering Change and Supplier Risk Intelligence on EIF

**Status:** Version 1.1, 2026-12-03. Phases 1–5 are implemented on synthetic data and a sandbox PLM (see §17); live adapters are not yet built. It combines two earlier drafts: OSLC change orchestration, and supplier risk assessment.

**Terminology:** in the OEM NPI scenario the user interface calls an ECO an **NPI change order**. This specification keeps "ECO" as the generic term; stored identifiers (such as `ECO-NB14-0031`) are unchanged.

**Module id:** `change_intelligence`
**API prefix:** `/api/v1/change-intelligence`

**Scope:**
- Engineering change (ECO) impact and effectivity/disposition decisions.
- Supplier risk events that trigger or inform those changes.
- Both run on one graph, one solver, one approval gate and one write-back path.

**Classification:** internal. Some source material behind the earlier drafts was supplied under confidentiality.

## 1. Principles

1. **Ownership stays with the source systems.**
   - PLM owns ECO identity, revisions and release.
   - ERP owns inventory, orders, planning and accounting.
   - MES owns WIP.
   - Supplier systems own their commitments.
   - This module owns analysis runs, scenarios, recommendations, evidence and transition plans.
2. **Deterministic services calculate; language models only explain.**
   - Deterministic services calculate quantities, dates, costs and risk scores.
   - Language models explain, extract and draft.
3. **Unknown is never zero.** This applies to costs, risk and evidence.
4. **No autonomous changes.**
   - Agents cannot approve, release or write back.
   - Every external write needs a named human approval of an exact plan hash and a fresh baseline.
5. **Additive only.** The module adds to EIF: it does not change existing APIs and keeps Semantica.

## 2. What EIF already provides (reuse, do not rebuild)

| Need | Existing EIF capability |
|---|---|
| OSLC CM, TRS, change control | OSLC service (8015): TRS feed and change-control pipeline |
| Durable agent orchestration | Agentic service (8012): durable workflows, goal deadlines, `max_decisions`, read-only goal mode |
| Idempotent writes | `Idempotency-Key` header on every service (`eif_platform/idempotency.py`) |
| Error contract | RFC 9457 problem+json with `code`, `retryable` and `errors[]` (`eif_platform/api_errors.py`) |
| Human gate for destructive operations | Single-use confirmation tokens; agent-initiated calls are refused (`eif_platform/confirmations.py`) |
| Loop protection | Per-agent-run and per-credential rate limits, plus a peer circuit breaker (`eif_platform/rate_limits.py`) |
| Tracing | `X-Request-ID`, `traceparent`, `X-EIF-Initiator`, `X-EIF-Agent-Run` across services |
| Ontology, SHACL, reasoning | Ontology service (8011), Semantica, SHACL core, OWL-DL reasoner |
| Graph | Neo4j through the graph service (8013) |
| Supplier notices, where-used, release gate | Computer OEM NPI module: JEP30 notice profiling, where-used impact with OWL role chains, golden gate, SWRL rules with governed approval |
| Project approval roles | Personal approval keys (`evidence_reviewer`, `decision_reviewer`) |

**Gaps to build:**
- ERP, MES and supplier adapters.
- A time-phased material balance.
- A constrained solver.
- A cost ledger.
- Risk scoring.
- Transition plans.
- Controlled PLM write-back.
- Tenant/site isolation in the graph.

## 3. Architecture

```mermaid
flowchart TD
    PLM[PLM / ECO system of record] --> OSLC[EIF OSLC service]
    ERP[ERP / MRP] --> AD[Enterprise adapters]
    MES[MES / WIP] --> AD
    SUP[Supplier feeds: PCN, EOL, disruption] --> AD
    OSLC --> SNAP[Snapshot and identity resolution]
    AD --> SNAP
    SNAP --> KG[Ontology + Neo4j impact graph]
    SNAP --> EV[PostgreSQL evidence and ledger]
    KG --> ORCH[EIF agentic service: durable runs]
    EV --> ORCH
    ORCH --> CALC[Deterministic balance, risk and solver services]
    CALC --> ORCH
    ORCH --> UI[Change and supplier risk workbench]
    UI --> GATE[Approval gate: exact plan hash]
    GATE --> WB[Controlled write-back]
    WB --> OSLC
    WB --> AD
    WB --> AUDIT[Audit and reconciliation]
```

**Triggers:**
- An ECO launched from PLM.
- A supplier risk event (PCN, EOL, quality escape, disruption).

Both start the same analysis run.

## 4. OSLC contract

1. **Discovery.** Configure a trusted provider catalog and its authentication. Discover service providers, query capabilities, creation factories, resource shapes and delegated dialogs. Record the negotiated OSLC Core/CM versions; do not assume 3.0.
2. **Reading an ECO.** Resolve the ECO URI from the launch context and GET it as RDF. Capture the ETag, source URI, retrieval time, configuration context and revision.
3. **Linked resources.** Query linked changes, affected items, requirements (RM), tests and qualifications (QM) only through advertised links or configured mappings. Follow pagination.
4. **Synchronization.** Use TRS where the provider supports it; otherwise use webhooks, or polling plus periodic reconciliation. Deduplicate events and handle deletions.
5. **Validation.** Validate incoming RDF against provider shapes and local SHACL. Preserve unknown predicates and the original identifiers.
6. **Write-back.**
   - Fetch a fresh copy, send `If-Match`, then reread to verify.
   - On HTTP 412 or semantic drift, invalidate the approval and re-analyze.
   - **Providers without ETag support default to manual transfer.**
7. **Custom predicates.** Never send a custom predicate to a provider that does not permit it; keep a link registry on our side instead.

| Concept | Representation |
|---|---|
| ECO, supplier-driven change | `oslc_cm:ChangeRequest` (where the provider maps it) |
| Identifier, title, description, status | `dcterms:*`, `oslc_cm:status` (vendor lifecycle mapping preserved) |
| Affected item, revision, plant effectivity | `ci:` extension or vendor mapping |
| Inventory, WIP, PO, demand, scenario, cost, disposition, risk | `ci:` vocabulary (not OSLC) |
| Evidence and decision lineage | PROV-O |

Namespace: `ci: <https://eif-dt.example/ns/change-intelligence#>`

```turtle
@prefix oslc_cm: <http://open-services.net/ns/cm#> .
@prefix dcterms: <http://purl.org/dc/terms/> .
@prefix ci: <https://eif-dt.example/ns/change-intelligence#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
<https://plm.eif-dt.example/change/123> a oslc_cm:ChangeRequest ;
  dcterms:identifier "ECO-123" ;
  ci:affectedItem <https://plm.eif-dt.example/item/A/rev/B> ;
  ci:triggeredBy <https://eif-dt.example/ci/risk-event/77> ;
  ci:hasScenario <https://eif-dt.example/ci/scenario/42> .
<https://eif-dt.example/ci/scenario/42> a ci:ImplementationScenario ;
  ci:proposedEffectivity "2027-01-15"^^xsd:date ;
  ci:currency "USD" ; ci:estimatedCost "1200.00"^^xsd:decimal .
```

## 5. Ontology and graph

**Classes:**
- **Change and product structure:** ChangeRequest, AffectedItem, ItemRevision, BOMOccurrence, Effectivity.
- **Sites and suppliers:** Site, Supplier, SupplierSite, ApprovedSource, SourceAllocation.
- **Supply and demand:** InventoryLot, WorkOrder, PurchaseOrderLine, DemandBucket.
- **Qualification and risk:** Qualification, RiskEvent, RiskAssessment.
- **Decisions:** Scenario, DispositionAllocation, CostComponent, Conflict, Mitigation, Approval, TransitionPlan, ActionItem.
- **Evidence:** EvidenceSnapshot.

**Edges:**
- **Product structure:** AFFECTS, SUPERSEDES, HAS_OCCURRENCE, USES_REVISION, WHERE_USED_IN.
- **Sourcing and supply:** SOURCED_FROM, DEPENDS_ON (sub-tier), STOCKED_AT, SUPPLIED_BY, ALLOCATED_TO, CONSUMES.
- **Risk and decisions:** EXPOSED_TO, TRIGGERS_CHANGE, CONFLICTS_WITH, HAS_SCENARIO, HAS_DISPOSITION, DERIVED_FROM, APPROVED_BY, IMPLEMENTED_BY.

**Identity:**
- Key every object by tenant + source system + object URI.
- Key an item revision by item revision + organization + configuration/effectivity context.
- Use the BOM occurrence id, not just the item id.
- Never merge equal part numbers across organizations without a verified cross-reference.

**Each value preserves:**
- UOM, currency and time zone.
- Source version and effective interval.
- Provenance and access labels.

**Stores:**
- RDF/OWL holds the shared semantics; SHACL enforces closed-world rules.
- Neo4j is a rebuildable traversal projection of the canonical RDF identities. No independent dual writes.

**Tenant/site isolation (decision required in Phase 0):**
- Option A: separate Neo4j databases per tenant.
- Option B: mandatory `tenant` and `site` properties, enforced by a query wrapper that injects the filters.
- **Default to B for the pilot**, with a test that fails on any unfiltered query.

**Traversals:**
- Every traversal carries a revision/effectivity filter, a depth bound, pagination and a `truncated` flag.
- A truncated result is never reported as complete.

```cypher
MATCH (c:ChangeRequest {uri:$ecoUri, tenant:$tenant})-[:AFFECTS]->(r:ItemRevision)
MATCH p=(r)-[:WHERE_USED_IN*0..8]->(parent:ItemRevision {tenant:$tenant})
WHERE parent.effective_from <= $asOf AND (parent.effective_to IS NULL OR parent.effective_to > $asOf)
RETURN DISTINCT parent.uri AS impactedRevision, length(p) AS depth
ORDER BY depth, impactedRevision SKIP $offset LIMIT $limit
```

## 6. Agent orchestration (EIF agentic service)

The table lists the target agents. **Implemented today** says how each runs in this release: seven workflow steps run as deterministic step functions in the agentic service, one AI agent recommends, and the remaining responsibilities are carried out inside the deterministic calculation services (§7).

| Agent | Responsibility | Typed output | Implemented today |
|---|---|---|---|
| Supervisor | Schedules bounded work, checkpoints and joins | Run manifest, next state | Workflow step Intake |
| Change | CM resource, affected items, revisions, linked changes | Change baseline | Workflow step Snapshot |
| Supplier intelligence | PCN/EOL/disruption intake and deduplication; supplier-site-part scope | Risk event, scope | Workflow step RiskAssessment; risk-event intake API |
| BOM impact | Where-used, substitutions, configurations | Impact paths and completeness | Workflow step ImpactAnalysis |
| Supply | Inventory, WIP, POs, subcontractor commitments | Time-phased supply and liability | Inside the §7.1 balance |
| Demand | MRP, forecasts, firm orders, service demand | Demand buckets and assumptions | Inside the §7.1 balance |
| Alternate sourcing | Qualified alternates and qualification gaps | Candidate sources | Not yet built |
| Disposition | Approved material policies, rework capability | Feasible actions and constraints | Inside the §7.2 solver |
| Scenario | Calls the solver | Ranked feasible scenarios | Workflow step ScenarioSolve |
| Conflict | Overlapping ECOs and shared reservations | Conflicts and resolution proposals | Workflow step ConflictReview |
| Finance | Calls the cost engine | Reconciled cost ledger | Inside the §7.2 cost ledger |
| Transition | Selected scenario and approved rules | Draft plan, role-assigned actions | Transition plan built at write-back (Phase 5) |
| Verification | Evidence freshness, solver result, policy, completeness | Pass/fail findings | Workflow step Validation |
| AI recommendation | Picks a solved scenario and gives cited reasons | Scenario id, cited reasons, accepted or not | `workflows/{id}/recommendation`, called at AnalystReview |

**Run controls:**
- Each run wraps tool calls in `agent_scope(run_id)`. Every downstream call is therefore tagged `X-EIF-Initiator: agent` and limited per run.
- Destructive or write routes refuse agent-initiated calls.
- Tools are scoped and read-only, with typed schemas. There is no shell, SQL or write credential.
- Retrieved descriptions and supplier documents are untrusted data.
- Iterations, tool calls, context, time and concurrency are bounded.
- Transient reads are retried with backoff; persistent failures go to an analyst.
- Target design: BOM, supply and demand collection run in parallel after identity resolution and are joined before solving. **Current release:** the steps run one after another in one service; parallel collection comes with live adapters.
- On a 16 GB host, run one small local model and one inference worker, and parallelize I/O.

```mermaid
stateDiagram-v2
    [*] --> Intake
    Intake --> Snapshot
    Snapshot --> ImpactAnalysis
    ImpactAnalysis --> RiskAssessment
    RiskAssessment --> ScenarioSolve
    ScenarioSolve --> ConflictReview
    ConflictReview --> ScenarioSolve: bounded revision
    ConflictReview --> Validation
    Validation --> AnalystReview: pass
    Validation --> Blocked: missing or inconsistent evidence
    AnalystReview --> ScenarioSolve: override
    AnalystReview --> CCBReview: submit
    CCBReview --> AnalystReview: reject
    CCBReview --> Approved: approve exact plan hash
    Approved --> WriteBack: fresh baseline and permission check
    Approved --> Snapshot: stale baseline
    WriteBack --> Released: PLM release confirmed
    WriteBack --> Blocked: partial failure
    Released --> ExecutionTracking
    ExecutionTracking --> Reconciled
    Reconciled --> [*]
```

These internal states map onto the PLM lifecycle; they never overwrite it. Analysis approval, PLM release and ERP execution authorization are three separate gates.

### 6.1 Event-to-decision sequence

```mermaid
sequenceDiagram
    autonumber
    participant SRC as Supplier notice / PLM change order
    participant OSLC as OSLC and adapters
    participant WF as Agent workflow
    participant KG as Ontology + graph
    participant CALC as Rules, balance, solver
    participant AI as AI recommendation agent
    actor AN as Analyst
    actor CCB as Change board
    SRC->>OSLC: Notice or change order
    OSLC->>WF: Intake (deduplicated) and snapshot
    WF->>KG: Where-used paths, golden baselines
    WF->>CALC: Risk dimensions, rules R01–R11, scenarios
    WF->>WF: Conflict review (bounded revisions), validation
    WF->>AI: Numbered evidence pack
    AI-->>WF: Scenario + cited reasons (gate checks both)
    WF-->>AN: Decision summary at AnalystReview
    AN->>CCB: Submit exact plan hash
    CCB->>WF: Approve with personal key
    WF->>OSLC: Write-back with If-Match, reread, reconcile
```

The AI agent never produces numbers that are used, never approves and never writes. If its pick is not a solved, submittable option or any reason lacks evidence, the engine's choice stands.

### 6.2 Engineering investigations (quality issues)

A quality investigation (for example the bearing overheating case) uses the same analysis without a supply calculation. It is shown under **Recommendations › Engineering investigation**.

1. An adapter traverses the ontology from the change to impacted parts, the investigation, its options, tests and requirements.
2. Each option is checked against each requirement with the same unit; the cheapest option that passes every requirement is the engine choice. Review rules B01–B07 apply.
3. The AI recommendation agent proposes an option with cited reasons, gated as above.
4. Which ontology relations play which role comes from a **mapping profile**: the mapping agent suggests it from the data, a graph analyst proposes it, and a data steward approves it with a personal key (the proposer cannot approve). Without an approved profile, built-in role names are used.

API: `investigations`, `investigations/{id}`, `investigations/{id}/recommendation`, `mapping-profiles` (list, suggest, propose, decide).

## 7. Deterministic calculations

### 7.1 Time-phased material balance (shared by effectivity and supplier risk)

For each item revision, site and time bucket:

```
eligible supply = usable opening inventory + confirmed receipts + eligible WIP completions + transfers in
                  - consumption - transfers out - approved cancellations
```

**Rules:**
- Keep physical inventory and open orders separate; never count WIP twice.
- Demand reflects old-revision eligibility before and after cutover, service demand, reservations and safety stock.
- Use lot or serial effectivity where required.
- Effectivity dates are interpreted in **the site's local time zone**. A cutover takes effect at 00:00 site-local on the effectivity date. Buckets are stored with the site's IANA zone.

### 7.2 Disposition and cost

**Allocation:**
- Each supply bucket is allocated across use-up, use-as-is (only with engineering permission), rework, scrap, return, cancellation (open orders only), transfer and approved retention.
- Allocations sum to available quantity: no negative inventory and no duplicate allocation.
- Shortages are tracked separately from excess.

**Cost to minimize:**
- scrap net of recovery, plus
- rework, plus
- cancellation liability, plus
- return/transfer, plus
- holding, plus
- incremental replacement, plus
- approved shortage/delay penalties.

**Cost rules:**
- Sunk cost is never counted twice.
- Currency conversion and rate versions are explicit.
- Unknown costs stay unknown and block approval.

### 7.3 Supplier risk

**Dimensions:**
- Financial, delivery, quality and capacity.
- Single-source dependency and sub-tier concentration.
- PCN/EOL, engineering readiness and compliance.
- Geopolitical, cybersecurity, sustainability and contractual liability.

**How risk is assessed:**
- Assess at supplier-site-part-revision level.
- Each value carries an evidence timestamp, confidence, scope and owner.
- **Until weights are calibrated against historical outcomes, show the dimensions separately with their confidence. Do not publish a single weighted score.** Calibrated weights are versioned and approved like rules.
- Mandatory safety and compliance gates override any score.
- *Time to survive* comes from the §7.1 balance. It is compared with *time to recover*.
- Correlated exposure through a shared sub-tier is counted once.

### 7.4 Solver

**Engine:**
- Use a MILP or CP-SAT solver with scaled integer quantities and costs.
- Adding OR-Tools is a dependency decision. It is not installed today; the OEM NPI module uses a bounded deterministic search.

**Scenarios:**
- Effectivity: immediate, fixed-date, use-up, optimized and analyst-defined.
- Supplier events: last-time buy, alternate source, redesign, phased dual sourcing, rework, transfer and use-up.

**Outputs:**
- A Pareto set over cost, effectivity date and risk.
- Sensitivity analysis.
- An explicit list of violated constraints when infeasible; a recommendation is never fabricated.

**Timeout acceptance:**
- A solver result carries `status`: `OPTIMAL`, `FEASIBLE`, `INFEASIBLE` or `TIMEOUT_NO_SOLUTION`, plus the optimality gap.
- `FEASIBLE` may be submitted only when the gap is at or below `CI_MAX_OPTIMALITY_GAP` (default 2%) **and** the analyst acknowledges the gap. The workbench shows the gap.
- `TIMEOUT_NO_SOLUTION` blocks submission.

**Worked example (synthetic):**
- 1,000 usable units on hand plus 200 firm incoming, against 700 eligible consumption before cutover, leaves 500 residual.
- Rework 300 at $4 = $1,200; scrap 200 at $8 net = $1,600; total $2,800.
- If the receipt can be cancelled, evaluate its liability and re-allocate, rather than subtracting it twice.

## 8. Rules

| Id | Rule |
|---|---|
| R01 | No release recommendation without resolved affected revisions and site scope |
| R02 | Every allocation has a source bucket, quantity, UOM, action, rate/evidence and policy version |
| R03 | No use-as-is or rework without engineering authorization and applicable qualification |
| R04 | No cancellation of received or non-cancellable quantities; supplier liability captured |
| R05 | Detect overlapping ECOs on a shared revision, BOM occurrence, site and effectivity interval |
| R06 | A manual override needs actor, reason, time, constraint validation and cost recomputation, and invalidates prior approvals |
| R07 | Stale MRP, a missing supplier response or inconsistent UOM blocks final approval (configurable freshness) |
| R08 | Approval binds the exact plan hash (§9); any change requires re-approval |
| R09 | No execution before PLM release and effectivity; every action is reconciled |
| R10 | Supplier risk evidence older than its freshness policy cannot support a sourcing decision |
| R11 | Alternate sources need a qualification record valid for the part revision and site |

**Where the rules are enforced:**
- SHACL enforces structural rules.
- Application rules enforce temporal and cross-record checks.
- Solver constraints enforce allocation rules.

Rules are versioned, with tests. The OEM NPI rule governance flow (LLM draft → deterministic validation → dry run → named approver) is reused for new rules.

## 9. Plan hash (approval binding)

`plan_hash = SHA-256` of the canonical JSON below. Keys are sorted, numbers are decimal strings, dates are ISO-8601, and `null` is used for unknowns.

```json
{
  "schema": "ci.plan/1",
  "eco_uri": "...", "risk_event_ids": ["..."],
  "baseline": {"snapshot_id": "...", "source_etags": {"<uri>": "<etag>"}, "mrp_snapshot_at": "..."},
  "scenario": {"id": "...", "version": 3, "solver_status": "OPTIMAL", "optimality_gap": "0"},
  "effectivity_by_site": {"SITE-A": "2027-01-15"},
  "allocations": [{"bucket": "...", "action": "rework", "quantity": "300", "uom": "EA"}],
  "cost_total": {"amount": "2800.00", "currency": "USD", "rate_version": "..."},
  "rules_version": "...", "policy_version": "..."
}
```

**Binding rules:**
- Allocations are sorted by `(site, item_revision, bucket, action)`.
- The approval record stores the hash, the canonical document and the approver.
- Write-back recomputes the hash from current data. **Any difference blocks write-back and returns the run to Snapshot.**

## 10. API (`/api/v1/change-intelligence`, noun resources)

| Method and path | Purpose |
|---|---|
| POST `/analysis-runs` | Start from an ECO URI or a risk event, plus scope; returns 202 and the run id |
| GET `/analysis-runs/{id}` | State, completeness, progress |
| GET `/analysis-runs/{id}/impact?limit=&cursor=&fields=` | Paginated impact graph and evidence; carries `truncated` |
| POST `/risk-events` | Ingest a PCN, EOL or disruption event (deduplicated) |
| GET `/risk-assessments/{id}` | Dimensions, confidence, evidence |
| POST `/analysis-runs/{id}/scenarios` | Solve candidate scenarios |
| POST `/scenarios/{id}/overrides` | New scenario version, validated and recalculated |
| POST `/scenarios/{id}/submissions` | Freeze for review |
| POST `/scenarios/{id}/approvals` | Authorized decision on the exact plan hash |
| POST `/transition-plans/{id}/transfers` | Controlled PLM write-back |
| POST `/mitigations/{id}/executions` | Record an authorized mitigation action |
| GET `/transition-plans/{id}/executions` | Action receipts and reconciliation |

**Conventions:**
- Every mutating call takes the `Idempotency-Key` **header**; there is no key in the body.
- Errors are problem+json.
- Mutations use optimistic locking (`If-Match` on the scenario version).
- `approvals`, `transfers` and `executions` refuse agent-initiated calls and need a personal approval key with the matching role.

**Example run request:**

```http
POST /api/v1/change-intelligence/analysis-runs
Idempotency-Key: run-eco-123-v1
Content-Type: application/json

{"ecoUri":"https://plm.eif-dt.example/change/123","sites":["SITE-A"],"mode":"analysis-only"}
```

**A scenario result includes:**
- `baselineId`, `scenarioVersion` and `effectivityBySite`.
- `allocations` and `costBreakdown` (with `currency`).
- `shortages`, `conflicts` and `riskDimensions`.
- `feasibility`, `solverStatus` and `optimalityGap`.
- `assumptions`, `evidenceRefs` and `planHash`.

## 11. Persistence

**PostgreSQL tables:**
- **Runs and source data:** `ci_analysis_run`, `ci_source_snapshot`, `ci_identity_mapping`.
- **Supplier risk:** `ci_risk_event`, `ci_risk_assessment`.
- **Scenarios and costs:** `ci_scenario`, `ci_scenario_allocation`, `ci_cost_component`, `ci_conflict`.
- **Decisions and plans:** `ci_approval`, `ci_transition_plan`, `ci_action_item`, `ci_mitigation`.
- **Execution and audit:** `ci_outbox`, `ci_execution_receipt`, `ci_audit_event`.

**Data rules:**
- Additive migrations behind a feature flag (`CI_ENABLED`).
- Immutable scenario versions, foreign keys and decimal costs.
- Tenant isolation.
- Raw evidence is stored with a checksum and a retention policy.
- Secrets stay out of prompts and logs.

## 12. Workbench pages

- **ECO launch and affected items:** old and new revision, organization.
- **Disposition lists:** split or regenerate.
- **Scenarios:** summary (date vs cost Pareto), cost drilldown with overrides.
- **Transition plan:** buyer and planner actions.
- **Supplier views:** supplier cockpit, Supplier 360, multi-tier graph, product heatmap, risk event inbox, alternate sourcing workbench.
- **Review and tracking:** conflict inbox, CCB workbench, mitigation tracker, execution dashboard, agent observatory.

Every page shows source freshness and missing-data indicators.

**Roles:** analyst, buyer, planner, supplier coordinator, procurement, quality, finance, CCB and administrator.

## 13. Safe execution

- **Coordination:** transactional outbox plus a saga; distributed ACID across PLM/ERP is not assumed.
- **Action records:** each intended action has a precondition, an idempotency key and an external receipt.
- **Partial failure:** stop dependent actions, reconcile and escalate. Never repeat a non-idempotent operation blindly.
- **Compensation** needs business authorization, especially after physical scrap or a supplier cancellation.
- **Audit:**
  - Recorded per action: actor, initiator (human or agent), model version, tool calls, input and output hashes, approval, timestamps and source references.
  - Correlated across services by `X-Request-ID`.
- **The MVP excludes** autonomous physical disposition, supplier cancellation and any autonomous write.

## 14. Standards

**Lifecycle and change links:**
- OSLC CM, RM, QM and AM, plus Configuration Management, for lifecycle links.

**Product data and supplier notices:**
- STEP AP242 ed. 5 and AP239 for product and lifecycle data. These are already loaded by the EIF schema loader.
- JEDEC JEP30, IEC 62474, IPC-2581 and IPC PDX for product and material exchange.
  - **Licensed schemas are read from the customer's own folder** (as with `COEM_JEP30_SCHEMA_DIR`). They are never bundled.

**Risk, quality and continuity practice:**
- ISO 31000 and IEC 31010 (risk), ISO 9001 (supplier quality).
- ISO 28000 and ISO 22301 (security and continuity), ISO 20400 (sustainable procurement).
- NIST SP 800-161 (cyber supply chain).

Editions, licensing and applicability must be verified before claiming conformance.

## 15. Delivery

| Phase | Deliverable | Exit criterion |
|---|---|---|
| 0 | Provider capability and data mapping audit; tenant isolation decision | Auth, shapes, lifecycle, write operations, ERP data and identity keys confirmed |
| 1 | Read-only ECO and supplier-event ingestion, as an extension of the OEM NPI module | One ECO and one PCN resolve with versioned affected items and site supply/demand |
| 2 | Graph impact, rules R01–R11, risk dimensions | Where-used fixtures match expected paths; missing data blocks completeness |
| 3 | Balance, solver, cost ledger, workbench | Quantity conservation, cost reconciliation, infeasibility, gap acceptance and override tests pass |
| 4 | Agent workflow and CCB | Durable resume, bounded retries, evidence citations, plan-hash invalidation verified |
| 5 | Sandbox write-back | Stale ETag, duplicate requests and partial failure handled; reread confirms the transfer |
| 6 | Controlled pilot | Actual costs and cycle times vs baseline; business sign-off |

**Tests:**
- Integration contracts: provider contract tests; RDF/SHACL fixtures.
- Data edge cases:
  - BOM cycles and revision overlap.
  - Multi-site UOM, currency and time zone.
  - WIP double counting and PO cancellation limits.
  - Missing supplier tiers and shared sub-tier correlation.
- Solver: optimality on small enumerated cases; gap acceptance.
- Concurrency and freshness: concurrent ECO allocation; stale MRP and stale risk evidence.
- Security: prompt injection; unauthorized and agent-initiated approvals.
- Resilience: duplicate events, restart/resume, partial write-back, reconciliation, offline LLM.

**KPIs:**
- Analysis cycle time and CCB decision latency.
- Actual vs predicted disposition cost, excess units and shortage exposure.
- Evidence-complete runs and conflict-detection recall.
- Risk prediction vs outcome, write-back success and reconciliation lag.

Establish the baseline before claiming any savings.

## 16. Open decisions

1. Tenant isolation: separate Neo4j databases or enforced labels (default: labels for the pilot).
2. Whether to add OR-Tools as a dependency.
3. Target PLM, ERP and MES vendors and versions, and OSLC provider availability.
4. CCB authority, site calendars, costing policy, effectivity granularity, freshness thresholds.
5. Supplier data access and licensing for supplier-risk feeds.
6. Initial `CI_MAX_OPTIMALITY_GAP` and evidence freshness values.

## 17. Implementation status

**Phase 1 (read-only intake and resolution) is implemented on synthetic data.**
- **Module code:** `backend/plugins/computer_oem_npi/computer_oem_npi/change.py`.
- **Data:** `backend/plugins/computer_oem_npi/synthetic/change-and-supply.json` holds the PLM change order, the two sites and the ERP/MES supply and demand.
- **API:** `/api/v1/change-intelligence` on the agentic service, with these resources:
  - `change-orders`
  - `risk-events` (deduplicated intake)
  - `analysis-runs`
  - `analysis-runs/{id}/impact`
- **Page:** Decision intelligence › Change Impact, with two tabs: NPI change orders and supplier risk events. Engineering investigations (§6.2) are under Decision intelligence › Recommendations.
- **Setting:** `CI_ENABLED=false` hides the API and page in an environment.

**Exit criterion, met:**
- ECO-NB14-0031 and notice SN-2026-0412 resolve to versioned affected items, where-used, Golden baselines to reassess, and each site's weekly supply and demand around a site-local cutover.

**How the balance is calculated:**
- Quality-held stock and unconfirmed orders are excluded.
- WIP that has already issued the part is not counted again.
- A missing MES feed is reported as Unknown, and the run is marked incomplete.

**Phase 2 (graph impact, rules R01–R11, risk dimensions) is implemented on synthetic data.**
- **Module code:** `computer_oem_npi/change_analysis.py`.
- **API:** `where-used` and `risk-assessments`; rules and risk are also returned with each change order, supplier event and analysis run.
- **Where-used:**
  - Climbs effective BOM occurrences (keyed by occurrence id) to platform options and Golden baselines.
  - Depth bound 8, effectivity filter (`as_of`), paging and a `truncated` flag. A truncated result is never complete.
- **Rules:**
  - Evaluated now: R01, R04, R05, R07, R10 and R11. R05 detects the overlapping ECO-R2-0007.
  - Reported as later phase, never as pass: R02, R03, R06, R08 and R09.
  - Any failing or unknown rule blocks the release recommendation.
- **Risk:**
  - All 13 dimensions are assessed per supplier, part and revision, each with confidence, evidence date and owner.
  - Stale evidence is marked; missing evidence is "No evidence", not low. No combined score is published.
  - Time to survive comes from the §7.1 balance and is compared with time to recover.
  - A shared sub-tier part (the NAND package) is one exposure across every component built from it.
- **Exit criterion, met:**
  - Where-used fixtures match the expected paths (`backend/tests/test_change_intelligence_phase2.py`).
  - Missing data blocks completeness.

**Phase 3 (balance, solver, cost ledger, workbench) is implemented on synthetic data.**
- **Module code:** `computer_oem_npi/change_solver.py`.
- **Data:** cost policy in `change-and-supply.json`.
- **API:**
  - `analysis-runs/{id}/scenarios`
  - `scenarios/{id}`
  - `scenarios/{id}/overrides` (`If-Match` version, 412 when stale)
  - `scenarios/{id}/submissions`
- **Solver:**
  - Bounded deterministic search over every candidate cutover week per site; OR-Tools is not used.
  - For a fixed week, the left-over old stock and post-cutover orders go to the cheapest legal action within capacity: cancel inside the window, transfer, return within the allowance, then scrap. Use-as-is and rework need authorization (R03).
  - An exhaustive search is `OPTIMAL` with gap 0.
  - A bounded search is `FEASIBLE` with a valid gap; its lower bound is the price-difference term that every plan for a week pays.
  - Other statuses: `INFEASIBLE` lists the violated constraints; `TIMEOUT_NO_SOLUTION` blocks submission.
  - The optimized scenario also returns the non-dominated set over cost, cutover date and shortage.
- **Cost ledger (Decimal):**
  - Categories: scrap net of recovery, rework, cancellation liability, return/transfer, holding, incremental replacement and approved shortage penalty.
  - Each total carries its currency and rate version. Unknown costs stay unknown and block submission.
  - Received stock is valued once.
- **Scenarios:**
  - Fixed-date, immediate, use-up and lowest-cost; overrides make them analyst-defined.
  - An override is validated (the bucket must be fully allocated, within capacities, with authorized actions only), recomputed, saved as a new version, and invalidates earlier submissions (R06).
  - Submission needs `OPTIMAL`, or `FEASIBLE` with a gap ≤ `CI_MAX_OPTIMALITY_GAP` plus the analyst's acknowledgement. R02, R03 and R06 must pass and every cost must be known. It stores the §9 plan hash and canonical document.
- **Exit criterion, met:** quantity conservation, cost reconciliation, infeasibility, gap acceptance and override tests pass (`backend/tests/test_change_intelligence_phase3.py`).

**Phase 4 (agent workflow and CCB) is implemented on synthetic data.**
- **Module code:** `computer_oem_npi/change_workflow.py`.
- **API:**
  - `workflows` (start, list), `workflows/{id}`, `workflows/{id}/resume`
  - `workflows/{id}/briefing` (`narrate=true` asks the configured language model)
  - `workflows/{id}/write-back-check`
  - `scenarios/{id}/approvals` (CCB decision)
- **Workflow:**
  - Steps follow §6: Intake, Snapshot, ImpactAnalysis, RiskAssessment, ScenarioSolve, ConflictReview, Validation, then AnalystReview or Blocked. CCBReview and Approved follow from the scenario's submission and approval.
  - Every step result is checkpointed before the next step starts. Resume continues at the first step without a checkpoint; completed steps are not re-run.
  - Transient failures (timeouts, unavailable sources) are retried with exponential backoff, at most `CI_WORKFLOW_MAX_RETRIES` (default 3) times, then escalated to the analyst as Blocked.
  - Conflict review finds other change orders that cut the same old part over at the same site. When this plan's cutover is later, it revises the recommendation, at most `CI_WORKFLOW_MAX_REVISIONS` (default 2) times; beyond that the conflict is unresolved and blocks submission.
  - Steps run inside `agent_scope`, so any downstream call is marked agent-initiated.
- **Briefing:** every claim cites evidence ids (snapshot, analysis run, rules, scenarios, change orders, validation). A language-model summary is used only when every sentence cites existing evidence; otherwise, or when the model is offline, the deterministic briefing is shown with the reason.
- **CCB:**
  - Decided with a personal key (`decision_reviewer`); agent-initiated calls are refused with 403.
  - The decision must name the submitted plan hash. Approval recomputes the hash from current data and checks the snapshot fingerprint; any difference invalidates the submission and returns the workflow to Snapshot (409).
  - Open analysis findings (FAIL or UNKNOWN rules) must be explicitly accepted and are recorded on the approval.
  - Reject returns the workflow to AnalystReview.
  - R08: an override after approval voids it (the rule reports FAIL), and the workflow returns to AnalystReview.
  - The write-back check returns the run to Snapshot when the baseline changed after approval. Write-back itself is Phase 5; nothing is written.
- **GenAI recommendation agent:** POST `workflows/{id}/recommendation`, called automatically at AnalystReview.
  - The model (`CI_LLM_PROVIDER`, defaulting to `USE_LLM`; Anthropic, OpenAI, Mistral, AOI or Ollama through the platform's provider clients) sees only the cited evidence: snapshot, ontology impact (part class, where-used paths, platforms, golden baselines), risk findings, conflicts and the solved scenario options.
  - It returns a scenario and cited reasons. The proposal is used only when the scenario is a solved option, not set aside by conflict review, submittable when another option is, and every reason cites existing evidence. Otherwise, or when the model is unavailable, the engine's choice stands and the reasons are recorded.
  - Costs, quantities and dates always come from the calculation engine; the model never produces numbers that are used.
- **Exit criterion, met:** durable resume, bounded retries, evidence citations and plan-hash invalidation tests pass (`backend/tests/test_change_intelligence_phase4.py`).

**Phase 5 (sandbox write-back) is implemented against a sandbox PLM.**
- **Module code:** `computer_oem_npi/change_writeback.py`. The sandbox PLM (`COEM_PLM_SANDBOX`, default `data/computer-oem-npi/plm-sandbox.json`) holds one resource per change order and per affected item, each with an ETag. No real PLM, ERP or MES system is written.
- **API:**
  - POST `transition-plans/{workflow id}/transfers`: needs the `Idempotency-Key` header and a personal key (`decision_reviewer`); agent-initiated calls get 403.
  - GET `transition-plans/{workflow id}/executions`: action receipts, a fresh reconciliation against the sandbox, and R09.
- **Transfer:**
  - Only an Approved workflow is transferred, and only when the plan hash recomputes identically and the snapshot is still fresh. Otherwise 412, the approval is invalidated and the run returns to Snapshot.
  - Actions: set effectivity and disposition per site, then release the change order (which depends on all of them).
  - Each action reads a fresh copy, checks it against what was analyzed (semantic drift), writes with `If-Match`, and rereads to verify.
  - HTTP 412 or drift stops the transfer, marks dependent actions not started, invalidates the approval and returns the run to Snapshot.
  - A transient failure stops dependent actions and blocks the run at WriteBack. Agents cannot resume it. A retry with the same key rereads each unfinished action first; an action that already took effect is confirmed, not repeated.
  - The same key after completion returns the recorded transfer (200, `duplicate: true`) without writing. A different key for the same plan is refused.
  - Workflow states: Approved → WriteBack → Released, or Blocked.
  - R09 passes only when the change is released and every action is confirmed by reread.
- **Exit criterion, met:** stale ETag, semantic drift, duplicate requests and partial failure tests pass, and a reread confirms the transfer (`backend/tests/test_change_intelligence_phase5.py`).

**Not yet built:**
- Live PLM, ERP and MES adapters, including OSLC write-back to a real provider (Phase 0 audit).
- ERP and MES execution actions (cancellations, transfers, scrap): out of the MVP scope by §13.
- Separate agent processes: the Phase 4 agents are deterministic step functions in one service, run one after another.
- The Alternate sourcing agent.
- Records are kept in a JSON state file, not yet the `ci_*` PostgreSQL tables.
