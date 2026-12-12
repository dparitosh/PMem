# Decision ontology audit (2026-12-12)

Scope: `data/ceim/ceim-decision-v1.ttl`, its SHACL shapes, and the code that builds, checks and uses decision data.
The audit itself changed no code, ontology or Windchill data; later fixes are marked in the table.

## Result

The ontology is valid and logically consistent, but it does not currently decide anything for Windchill changes.
None of the 17 stored decision runs on this PC passed the ontology gate: 16 had no projection (`projection_missing`)
and 1 stopped at `source_scope_unverified`. The one recommendation sent to Windchill (00009, OPT-HS-B) came from the
engineering investigation's requirement checks, not from this ontology.

## What is sound

- HermiT: consistent, no unsatisfiable classes. 15 classes, 17 object properties, 7 data properties.
- A projection cannot bring its own schema, an inferred type, literals or blank nodes (`decision_validation.read_case`).
- Wrong revision, wrong configuration, missing escape evidence and a doubly typed finding are all refused.
- Every result says `advisory_only` and `authority_verified: false`, and is bound to ontology, shape and projection hashes.
- The D6 demo file uses only declared terms. 73 related tests pass.

## Findings

| # | Severity | Finding | Evidence |
|---|---|---|---|
| D1 | High | A Windchill change cannot pass the gate. (a) The event never sends `revision_uri`, which the gate requires. (b) The gate accepts exactly one affected revision, while investigations list several (3 and 4 here). (c) Each source must be an OSLC `TestResult` named `urn:eif:record:<id>`, an identifier the projection makes up. | `event_sync.py` (no `revision_uri`); `goal_routes._assess_plm_projection`, `_resolve_plm_qm_records`; `decision_projection.build` |
| D2 | High | 00009 was recommended without this gate. With `projection_missing`, `plm_publication_summary` falls back to the linked investigation, and `_investigation_result` sets `finding_coverage: 'verified'` when an option passes its requirement checks. The outcome in Windchill therefore says "verified" for OPT-HS-B and OPT-HS-D although no cause or escape-point link was checked. The disposition is correctly `review_required`. **Fixed the same day:** the fallback now says `requirements_met` or `requirements_not_met`; files already in Windchill are unchanged. | stored goal run; `00009-v341300-r2.json` |
| D3 | High | The projection states links that nobody recorded. Every evidence item is declared applicable to every affected item, and every option that passes its checks is declared to address both findings. The revision and option checks then pass by construction. Affected items that are process operations (`OP-ASSY-040`) are also stated as revisions. | `decision_projection.build`; CHG-INV-045 passes for OPT-HS-B and OPT-HS-D, with an inspection plan (`INSP-PLAN-HS-020`) as escape evidence |
| D4 | Medium | The gate accepts weak evidence: one evidence item for both findings, one source record for both, evidence that is its own source, and an option that is also a criterion and evidence. The only disjointness is between the two finding types. | probes against `validate_case` |
| D5 | Medium | The reasoner adds no assurance on evidence: an option whose findings have no evidence at all is still `entailed`. It repeats the link test that validation already does. The class comment says so, but the status name reads as a stronger result. | probe against `check_option_links` |
| D6 | Medium | The decision itself cannot be expressed: no selected option, decision maker, rationale, date, requirement check or approval. `Disposition` and `effectivenessResult` are allowed but never written. No code was found that writes projections or outcomes to the graph, so decisions cannot be queried there. | term usage search |
| D7 | Medium | Corrective work, effectiveness, prevention and lesson terms have no SHACL shapes; their rules exist only in Python. | `oslc_service/correction_evidence.py`, `correction_closure.py` |
| D8 | Medium | Subclasses do not work as evidence. `EffectivenessResult` is a subclass of `Evidence`, but is refused because the code matches the exact type and SHACL runs without the ontology. | probe |
| D9 | Medium | Option, evidence and revision identifiers are not scoped to a case (`urn:eif:option:OPT-B`), so two cases can collide once stored together. The outcome field `preferred_option_iris` holds `OPT-HS-B`, which is not an IRI. | `decision_projection._iri`; 00009 outcome |
| D10 | Low | The criterion is a placeholder (`<case>-requirements`); the real requirements and their PASS or FAIL results are not carried. | `decision_projection.build` |
| D11 | Low | Documentation: no term has a label, 6 of 39 have a comment, none has a domain, 9 of 17 object properties have a range, and there is no version or version IRI. The namespace is a stored identifier and should stay. | term counts |
| D12 | Low | Root cause and solution agent results (causes, escape point, options) are not expressed in this ontology. | term usage search |

## Recommended order

1. **D2:** use a separate coverage value for "meets requirements", so "verified" is kept for checked cause and escape-point links.
2. **D3:** state only recorded links: per evidence item, the items it covers; per option, the findings it addresses. Needs those links in the investigation data.
3. **D1:** send the affected revisions, let the gate check a set, and define which quality records count as a source. Do this after D3: opening the gate first would let invented links pass.
4. **D4, D8, D9:** tighten the shapes, support subclasses, scope identifiers to the case.
5. **D6, D7, D10 to D12:** version 1.1 with the decision record, shapes for the later steps, labels and definitions.

## Not checked

The reasoner with a large model, behaviour on other installations, and whether the recorded findings are right as engineering.
