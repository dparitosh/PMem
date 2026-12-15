# Windchill source mapping agent (design)

Status: partly built (2026-12-15).

- **Built:** the Windchill attribute profile for the RCA agent (`backend/windchill_mcp/attribute_profile.py`, the RCA evidence change, the API below, and `backend/tests/test_windchill_attribute_profile.py`).
- **Not built yet:** the OData mapping draft step, the `PartUsage` mapping pack change, and the screens.

## Problem

Windchill records reach EIF in two ways, and neither works out what the records mean.

| Route | What happens today | Gap |
|---|---|---|
| Data Pipelines, REST/OData source ([REST-SOURCES.md](REST-SOURCES.md)) | Records are acquired page by page and kept as a JSON artifact. In the CEIM projection step (`connector_semantics.py`), a person types the mapping file, source type, identity field and every field mapping. | Nobody proposes the mapping. Nested values (`State.Value`, `Quantity.Value`) are rejected. No relationships are produced. |
| Import, JSON upload (`DataImportService._parse_json`) | Every object becomes a `JSONObject` and every array a `JSONArray`. The auto ontology has two classes and `CONTAINS`. | Windchill types, identities and usage links are lost. The Semantic Bridge Planner then has only "JSONObject" to match. |

The existing agents (Ontology Intake, Semantic Bridge Planner, CEIM Mapper, Ontology Steward) all work on a mapping or ontology that already exists. None drafts one from source records.

## Goal

Add one agent step between **Acquire records** and **CEIM projection**. It reads the acquired Windchill records and drafts the mapping a person would otherwise type. A data steward approves the draft. Nothing is published, and nothing is written to Windchill.

Out of scope: changing Windchill; automatic approval; new ontologies without review; sources other than Windchill (the design is generic, but this first version ships the Windchill rules only).

## Where it sits

```
Register REST source -> Acquire records -> [Draft mapping (agent)] -> Steward review -> CEIM projection -> Release -> Publish
                                            new                       new              existing, now fed by the approved draft
```

## What the agent drafts

For one acquisition run (one artifact of at most 1,000 records), the draft holds:

1. **Record types.** For each group of records: the CEIM source type (`Part`, `Document`, `ChangeRequest`, and the new `PartUsage`), with the evidence used. For example: `ID` starts with `OR:wt.part.WTPart:` (48 of 48 rows).
2. **Identity field.** The field that is present, non-empty and unique in every row (`ID`, else `Number`), with counts.
3. **Field mapping.** Each CEIM property mapped to a source path. Paths may be nested (`State.Value`, `Quantity.Value`). Each entry carries a sample value and how often the path is filled.
4. **Relationships.** For OData navigation arrays such as `Uses[]`: the link type (`HAS_PART`), the target identity path (`Uses.ID` or `Uses.Number`), and the link properties (`quantity` from `Quantity.Value`, `unit` from `Quantity.Unit`). A target is linked only when its identity is found in the same batch or already exists in the graph. Otherwise it is listed as unresolved, never invented.
5. **Ontology terms.** For each record type, the candidate class from the registered Windchill alignment ontology (`wc:Part` ≡ `ap242:Part`, and so on). These come from the existing Semantic Bridge Planner, which now receives real type names instead of "JSONObject".
6. **Unmapped and problems.** Fields that matched nothing, conflicting identities, and any AI answer that was rejected, with the reason.

## How it decides: rules first, AI only for gaps

This is the same pattern as the existing change mapping agent (`/mapping-profiles/suggestions`).

1. **Rules (deterministic, always run).**
   - Type from the Windchill object reference prefix (`wt.part.WTPart`, `wt.doc.WTDocument`, `wt.change2.WTChangeRequest2`), else from `@odata.type`.
   - Identity: the first of `ID`, `Number` that is unique and filled in every row.
   - Fields: exact or normalized name match between source paths and the CEIM properties of the mapping pack (`Number` -> `part_number`, `Version` -> `revision`, `State.Value` -> `status`).
   - Relationships: OData navigation arrays whose items carry an `ID` or `Number`.
2. **AI (optional, `ai=true`).** Only the types and fields the rules left unmapped are sent to the model, with up to 3 sample values per field. The model may only pick from the source paths present in the data and the CEIM properties in the pack. It returns JSON only.
3. **Check every AI answer against the data.** An answer is accepted only if the path exists, the target property exists in the pack, the property isn't already used, and the sample values have the right type. Rejected answers go to "problems" with a reason. If the model is unavailable, the rules draft is still returned.
4. **Bounded input.** The input is at most 1,000 records, the prompt holds at most 64 fields, and every input is treated as data, never as instructions (the existing `prompt_security.protect`).

Every entry records `how`: `rule`, or `AI suggestion; confirm`.

## Steward review

- The draft is stored as a proposal tied to the acquisition run and the source artifact's digest. If the artifact changes, the draft is void.
- A steward with the `evidence_reviewer` role approves or returns it with their personal approval key and a reason, as for mapping profiles today.
- An approved draft fills the CEIM projection step. The person can still change it there, and the step's existing checks still run.

## Changes needed

| Area | Change |
|---|---|
| `data/ceim/mapping-packs/windchill.json` | Add `PartUsage` (`quantity`, `unit`) and the `Uses` relationship. Bump the version to 1.2.0. |
| `backend/data_pipeline_service/source_mapping_agent.py` (new) | Profile the records, rules draft, optional AI gap-fill, check against the data. |
| `backend/data_pipeline_service/connector_semantics.py` | Accept nested source paths (dot notation, scalars only) and an approved draft ID. Build relationships from the draft. |
| `backend/agentic_service` | Add the agent "Source Mapping Agent" to `catalog.json`, with tools `source.profile` and `source.mapping.draft`. Approval stays outside the agent. |
| API | `POST /api/v1/pipelines/runs/{run_id}/mapping-drafts?ai=` to create a draft; `POST .../mapping-drafts/{id}/decision` to approve or return it. |
| Frontend | In the CEIM projection step, add "Draft mapping" and show the draft as a table (source path, target, sample, how, coverage), with Approve and Return. |
| Import JSON route | Optional, later: when an upload looks like a Windchill OData response (`@odata.context` and `value`), offer to send it through the same agent instead of the generic parser. |

## Shared attribute profile for the RCA agent

### Gap

The Windchill poller, BOM sync, RCA agent and CAPA write-back read Windchill directly through the MCP server, not through the OData pipeline. Their field names are fixed in code. That works for standard Windchill fields, with one exception:

- `rca_evidence.py` adds only `Version`, `State`, `Source`, `DefaultUnit` and `FolderLocation` for each affected part, plus attributes whose names start with `EIF_`.
- A customer's own part attributes (material, hardness, weight, finish, supplier) are ignored unless they carry that prefix. The module comment promises "material and dimension attributes", but those are often exactly the facts a root cause rests on.

### Change

The same agent also drafts a **Windchill attribute profile**: which part attributes carry which engineering meaning. The draft is made from a sample of parts read through MCP (read only), or from an acquired OData artifact.

| Meaning | Example source attributes |
|---|---|
| material | `Material`, `MATERIAL_SPEC`, `wt.iba.Material` |
| dimension | `Length`, `Diameter`, `Tolerance` |
| finish / treatment | `SurfaceFinish`, `HeatTreatment`, `Hardness` |
| supplier / make-buy | `Source`, `Supplier`, `MakeBuy` |
| mass | `Weight`, `Mass` |

- **Rules**: normalized name matching against these meanings.
- **AI gaps**: as above. Only attributes present in the sample are allowed, with up to 3 sample values each.
- **Approval**: a steward approves the profile with their approval key. It is versioned, and each source keeps one active profile.

### Use

- The RCA agent reads the approved attributes for each affected part and adds them as evidence, each labelled with its meaning (for example `material: 42CrMo4`). The existing `EIF_` rule and the 5 standard fields stay.
- If no profile is approved, RCA behaves exactly as today.
- The OData projection step can use the same profile to fill CEIM properties.
- The poller, BOM sync and CAPA write-back are unchanged. Their fixed fields already work, and the write-back targets only `EIF_` attributes.

### Extra changes

| Area | Change |
|---|---|
| `backend/windchill_mcp/attribute_profile.py` (new) | Sample parts through MCP (`wc_query`, read only, bounded), draft the profile, and store it with a decision. |
| `backend/windchill_mcp/rca_evidence.py` | Read the active approved profile and add its attributes to each part fact, within the existing evidence size limits. |
| Tests | With a profile, RCA evidence includes `material` for a part; without one, the evidence is unchanged; an attribute missing from a part is skipped, not a gap. |

### API (built)

All under `/api/v1/change-intelligence`, behind the graph read identity:

| Call | What it does |
|---|---|
| `GET /windchill/attribute-profiles` | Lists the meanings, the active profile and all profiles. |
| `POST /windchill/attribute-profiles/suggestions?sample=100&ai=false` | Reads up to 200 recently changed Design parts (read-only `wc_query`) and returns the rules suggestion. With `ai=true`, the model maps the leftover attributes; only sampled attributes with a known meaning are accepted. |
| `POST /windchill/attribute-profiles` | Proposes a profile, `{attributes: {name: meaning}, basis, note}`. |
| `POST /windchill/attribute-profiles/{id}/decision` | A steward approves or rejects it with `X-Approval-Key` (role `evidence_reviewer`). The proposer cannot approve their own profile. Approving supersedes the previous profile. |

The store is `WINDCHILL_ATTRIBUTE_PROFILE_STORE` (default `data/windchill/attribute-profiles.json`). Back it up with the other EIF data.

## Tests

- Rules: Windchill parts, documents and change requests with nested `State` and `Uses`; identity chosen; duplicates flagged.
- AI: model output naming a missing path or an unknown property is rejected; model unavailable still returns the rules draft; prompt text inside a record is not followed.
- Relationships: a usage target in the batch is linked; one outside the batch and the graph is unresolved.
- Governance: an approval without the reviewer role fails; a changed artifact voids the draft; the projection rejects a draft that isn't approved.
- End to end: a recorded Windchill OData response gives Part and PartUsage entities, `HAS_PART` links with quantities, and a SHACL-valid CEIM batch.

## Open questions

1. Should usage links to parts outside the batch be fetched from Windchill (an extra read through MCP) or left unresolved?
2. Is `PartUsage` a CEIM entity, or only properties on the `HAS_PART` link?
3. Should the AI step be on by default, or only on request?
4. How many parts should the attribute profile sample (for example, the parts affected by the last 50 changes)?
5. Should RCA show a profile attribute that is empty on a part as a gap, or skip it?
