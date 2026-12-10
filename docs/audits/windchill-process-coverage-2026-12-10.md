# Windchill process coverage and robustness: audit (2026-12-10)

**Scope:** whether EIF pulls all Windchill data needed for the target process (below), and how robust the pull is.
**Revision:** `cf9bc01` on `EIF`, plus the fix in this audit's commit. Live checks were read only, against the Windchill MCP server through APIM.

## Target process (from quality, 2026-12-10)

| # | Object | Windchill state | EIF agent | EIF output |
|---|---|---|---|---|
| 1 | CAPA | Investigation | RCA agent | Investigation outcome |
| 2 | CAPA | Implementation | Solution recommendation agent | Solution options and recommendation |
| 3 | Change | Open | Impact analysis agent | Change impact assessment |
| 4 | Change | Resolved (post audit) | Learning agent (data) | Change summary report |
| 5 | CAPA | Closure (post effectiveness) | Learning agent (data) | CAPA summary report |

## Live data check: can EIF read everything?

| Windchill set | Records | One query returns | Paging |
|---|---|---|---|
| Change requests | 15 (Open 5, Under Review 9, Implementation 1) | all | not needed |
| Change notices, problem reports, change tasks | 1, 1, 1 | all | not needed |
| Nonconformances | 5 (Evaluation 3, Intake 1, Closed 1) | all | not needed |
| CAPAs | 8 (Intake 2, Evaluation 1, Investigation 2, Implementation 2, Closure 1) | all | not needed |
| Parts | 930 versions (594 part numbers) | **25** | `skip` and next link work |
| Documents | 358 | **25** | `skip` and next link work |
| Process plans / operations | 5 / 25 | all | not needed |

EIF reads parts and documents **by number** (affected objects and BOM), so the 25-row page does not lose them. Any listing or search across parts or documents sees only the first 25, because EIF does not follow paging. The change and quality sets return everything today, but nothing in EIF would notice if the server began to page them.

## Stage by stage

| # | Windchill input EIF reads | Agent in EIF | Output | Started by the Windchill state? | Status |
|---|---|---|---|---|---|
| 1 | The CAPA, NCs, PRs, CAPAs and changes on the same parts, part attributes and BOM, process plans, EIF measurements by lot | RCA agent (`rca_agent.py`), with a gate on cited evidence and reviewer confirmation | Cited causes, occurrence cause, escape point, gaps | **No.** Run on demand in the Root cause analysis tab | Agent works live (CAPA-IM-0001, NC-IM-0001). No trigger on "Investigation" |
| 2 | **Not read:** the CAPA action plan and actions (`Plan`, `Actions`; empty on CAPA-IM-0001) | Option recommendation exists for an EIF investigation case (`change_investigation.py`), started from a change, not from a CAPA | Options checked against requirements, recommendation | **No** | Partial: not linked to CAPA "Implementation" |
| 3 | Change, affected objects, full BOM (batched), EIF case evidence, CAPA escape points | Change event, then impact and recommendation after Change Control approval | Decision, outcome JSON and PDF (optionally attached to the change) | Partly: **every** new or edited change is read, whatever its state | Works. Each event needs manual approval in Change Control |
| 4 | **Not read:** change resolution, audit result | **None.** The existing learning service holds ontology-mapping lessons, not change outcomes | **None** | No | Missing |
| 5 | **Not read:** CAPA effectiveness check, closure data | **None** | **None** | No | Missing |

## Robustness findings

| # | Finding | Effect | Severity | Action |
|---|---|---|---|---|
| R1 | The CAPA checkpoint was saved but dropped when the poller loaded its state | After each restart, CAPA edits between the two checkpoints could be missed | Medium | **Fixed in this commit**, test added |
| R2 | Windchill filters `LastModified` by date only (change requests); CAPAs ignore the filter | Same-day edits were missed (CR-IM-0002) | High | Fixed on 2026-12-10 (`2d76a35`): EIF reads from the previous day and compares the time itself. CAPAs are read newest first and compared in EIF |
| R3 | No paging (`skip` / next link) anywhere in EIF | Lists over 25 parts or documents are cut short; change and quality sets would be cut short silently if the server starts paging them | Medium | **Fixed** (follow-up commit): `event_sync.read_all`; live 930 parts, 358 documents read |
| R4 | Agents are not started by Windchill state (stages 1, 2, 4, 5) | Quality must start each RCA by hand. Nothing runs at Implementation, Resolved or Closure | High against the target process | **Partly fixed** (follow-up commit): orchestrator starts RCA on Investigation and tracks the other stages; all five stages now have agents (RCA, solution, impact, change and CAPA summaries) |
| R5 | Windchill numbers can change (CAPA 0000010008 became CAPA-IM-0001 on 2026-12-10) | Anything EIF saved under the old number no longer matches | Low | Use the Windchill master id as well as the number when tracking |
| R6 | One service account; no per-person attribution in Windchill reads | Audit trail in Windchill shows the service account | Low | Accepted (documented) |
| R7 | Every change event needs approval in Change Control before impact runs | Stage 3 output waits for a person | By design | Keep. Consider grouping approvals |
| R8 | Single poller process, state in a JSON file | A crash loses at most one cycle. Restart continues from the checkpoints | Low | Accepted |

## Evidence

| Check | Mode | Result |
|---|---|---|
| Counts and paging per Windchill set (`top` 1000, then `skip`) | live, read only | Table above |
| Windchill tests: `backend\.dt_venv\Scripts\python.exe -m pytest -q -p no:cacheprovider backend/tests -k windchill` | mocked | 137 passed |
| RCA agent on CAPA-IM-0001 and NC-IM-0001 | live Windchill, live model | Both passed the gate (see `docs/WINDCHILL_MCP_INTEGRATION.md` 2.3) |

## Not run

- The full backend and frontend suites.
- Any write to Windchill.
- A load test with more than a few hundred records per set.
