# Computer OEM NPI module (phase 1, demonstration)

A module-owned extension for notebooks and enterprise servers. It covers configuration feasibility, Golden baselines, rule findings, supplier notice impact and a launch recommendation. All data is synthetic and the vocabulary is the module's own. No existing application file is changed. The only file outside this folder is the new mapping pack `data/ceim/mapping-packs/computer-oem.json`, which the existing CEIM loader picks up by name.

## Run

From this folder, using the backend virtual environment:

```powershell
$env:COEM_JEP30_SCHEMA_DIR = 'D:\GenAI_Projects\SPLM_Folder\JEP30-10v10-0-0'   # optional, licensee's local schemas
..\..\.dt_venv\Scripts\python.exe -m computer_oem_npi.demo
..\..\.dt_venv\Scripts\python.exe -m pytest tests -p no:cacheprovider
```

The demo writes its files to `deliverables/computer-oem-npi/` (override with `COEM_OUT`), outside `backend/` so the backend release fingerprint does not change:
- `coem-demo-report.json`: every step and finding.
- `coem-demo-abox.ttl`: module instance data that can be imported through Import → Create ontology.
- `coem-demo-ceim-records.json`: the records normalized through the shared CEIM mapping pack.

## Demonstration thread

0. **JEP30 notice.** If the schema folder is set, a JEP30 PartModel discontinuation notice is profiled against the schemas, checked structurally and mapped. Identity is resolved only through explicit crosswalk identifiers. Anything not mapped is listed in the loss report.
1. **Variability.** The feasible space is counted per platform and market. Infeasible requests are explained with their rule ids, for example HW02 for memory technology, HW05 for power (N+1) and MKT01 for market.
2. **Golden baselines.** Each baseline is assessed against the rule registry. The release gate returns PASS, FAIL, UNKNOWN or NOT_APPLICABLE per rule, and a recommendation of GO, CONDITIONAL_GO, HOLD, NO_GO or INSUFFICIENT_EVIDENCE.
3. **Drift.** A simulated server inventory is compared with its Golden baseline. Each component is conformant, nonconformant, unknown, not applicable or an approved exception.
4. **Notice impact.** The notice is traced through where-used to the affected baselines, the qualifications to reassess and the feasible alternatives. OWL role chains, run in an isolated graph, reproduce the same impacts.
5. **Candidate revision.** A new candidate revision is derived. The historical Golden baseline and its hash are unchanged.
6. **Evidence update.** Appended evidence (source approval, declaration, requalification) moves the notebook candidate to GO. The server candidate stays INSUFFICIENT_EVIDENCE, because no requalification or declarations were supplied for it.

A recommendation is never a release. Authorized human approval is separate.

## Generalization

Engines know only generic constraint types and rule engines: `attribute_equal`, `capacity`, `requires`, `excludes` and `market_scope`, plus the source approval, declaration, notice, qualification-scope and golden-integrity engines. Product lines, rules, gate policy and source mappings are data. `test_new_platform_added_as_data_only` adds a workstation platform purely as data. Rule applicability follows the ontology class hierarchy.

## Limits and blockers

- **JEP30:** schemas are used from the licensee folder, not copied. Validation is structural, against a path profile. XSD 1.1 assertions and the remote imports (xmldsig, MathML, IEC 62474, IP-XACT) are not validated offline. Only a subset is mapped; the loss report lists the rest.
- **IPC-2581, IPC-175x, DMTF CIM/Redfish:** not acquired. IPC-2581 is blocked until a local copy of the schema is provided.
- **Engineering models:** the power and thermal checks are illustrative steady-state sums, not engineering models. Platform policies marked `illustrative_*` in the rule registry are invented examples.
- **Solver:** a deterministic bounded search, not CP-SAT. It is suitable for the demonstration size; no OR-Tools dependency was added.
- **CEIM types:** only the 18 core types exist. Supplier, Market and Golden Configuration are module classes, mapped down to Resource, Configuration and Document.

## Deploying with the NEXUS release

- **Runtime:** runs in the application's Python environment (`backend\.dt_venv`). All dependencies are already hash-pinned in `backend\requirements-lock.txt`; no separate install step.
- **Start / stop / status** (from the release root):
  `powershell -NoProfile -ExecutionPolicy Bypass -File .\backend\plugins\computer_oem_npi\scripts\manage-module.ps1 -Action Start|Stop|Status [-Port 8190]`
  Logs and PID: `logs\computer-oem-npi\`. Health: `GET /health`. Register the same command with the customer's process supervisor for restart-on-failure; the script itself is not a Windows service manager.
- **Network:** listens on loopback only (`COEM_HOST` overrides). Publish to users only through the customer's HTTPS gateway.
- **Authentication:** configuration checks are read-only. Proposing a rule needs a personal project approval key with the `evidence_reviewer` role; approving or rejecting needs `decision_reviewer`. Keys are verified by the application's project approval roles (same keys as Change Control); the recorded author/approver is the verified member. Keys are held in browser memory only.
- **Language model:** uses the application's provider configuration from `.env.local` (`COEM_LLM_PROVIDER`, default: the platform `USE_LLM`, which is `ollama` in customer environments). The model only drafts; it cannot approve.
- **State:** rule governance store `data\computer-oem-npi\rule-governance.json` (override `COEM_GOVERNANCE`); include it in backups. Demo outputs default to `deliverables\computer-oem-npi\` (`COEM_OUT`).
- **Licensed schemas:** set `COEM_JEP30_SCHEMA_DIR` to the customer's own JEP30 copy; schemas are never bundled.
- **Ontology:** import `coem-demo-ontology.ttl` (or the customer's module ontology) through Import → Create ontology and publish it through Change Control; the mapping pack `data\ceim\mapping-packs\computer-oem.json` ships with the release.
- **Release ZIP:** module tests are excluded; synthetic sample data is included and labelled synthetic.
