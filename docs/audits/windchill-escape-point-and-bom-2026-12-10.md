# Windchill escape point, edited changes and batched BOM: audit (2026-12-10)

**Scope:** commits `27d9373`, `5968945`, `e5091b7`, `d39d45e`, `c691180` on branch `EIF`, plus the fixes in this audit's commit.
**Tree:** the review ran on `c691180` with the fixes below uncommitted; there were no other tracked changes.

## What was reviewed

| Area | Files |
|---|---|
| Re-reading edited changes and edited CAPAs | `backend/windchill_mcp/poller.py`, `contract.py` (`changed_capas`) |
| Escape point (propose, confirm, evidence, optional CAPA write) | `backend/agentic_service/escape_point.py`, `change_intelligence_routes.py`, `backend/windchill_mcp/poller.py`, `contract.py` (`capa_description_update`), `frontend/src/pages/ChangeImpactPage.js` |
| BOM read in batches | `backend/windchill_mcp/bom_sync.py`, `contract.py` (`parts_with_links`) |
| Settings and docs | `config/deployment.env.example`, `docs/WINDCHILL_MCP_INTEGRATION.md`, `docs/WINDCHILL_CLASSIFICATION_REQUEST.md`, `docs/architecture/SERVICE_CATALOG.md` |

## Findings and fixes

| # | Finding | Severity | Fix |
|---|---|---|---|
| 1 | The AI-agent recommendation (`POST .../investigations/{id}/recommendation`) resolved the investigation without the confirmed escape point, and its fact list had no escape-point facts, so the agent could not cite it | Medium | The route applies the confirmation; `recommendation_context` adds confirmed escape-point evidence as a citable fact. Test `test_confirmed_escape_point_is_a_fact_the_agent_can_cite` |
| 2 | With `WINDCHILL_ESCAPE_WRITE_ENABLED=true`, a failed CAPA write was never retried, because the confirmation was already marked as seen | Low | Each cycle tries every confirmed escape point that hasn't been written yet. Each CAPA is still written at most once (the `escape_written` list, plus the check for an existing `Escape point:` line) |

## Checked, no change needed

- A proposal is never evidence. Only a confirmation (personal approval key, `rca_reviewer`, the "reviewed" tick, and a proposal digest check) adds `EIF-ESCAPE-<case>`.
- The CAPA write is off by default, is a PATCH of Description only with `confirm: true`, validates the OID, and keeps the existing text.
- The batched BOM filter validates each number and the view (no injection), and allows 1 to 50 numbers per query. A failed batch leaves the rest of the structure intact.
- The CAPA service ignores a `LastModified` filter (seen live), so EIF compares dates itself.
- If the confirmation store can't be read, the GET shows the proposal only, and nothing counts as confirmed.

## Evidence

| Check | Command | Mode | Result |
|---|---|---|---|
| Backend tests | `backend\.dt_venv\Scripts\python.exe -m pytest -q -p no:cacheprovider backend/tests -k "windchill or escape or investigation or change_intelligence"` | mocked | 224 passed (includes 1 test added by this audit) |
| Frontend test | `npx vitest run src/pages/ChangeImpactPage.test.js` | mocked | 9 passed (run on `5968945`) |
| Edited-CAPA discovery | scratch script, read only | live Windchill MCP | CAPA 0000010008 found; 00008 queued for re-read |
| Batched BOM, change 00008 | scratch script, read only | live Windchill MCP | 4 queries; IM-1500 > ASM-ROT-1500 > SHAFT-1500, BRG-6206-CN; OP-020; not truncated |
| Classification domain | `wc_describe_domain ClfStructure` | live | `Unknown domain`: blocked, request sent to the MCP team (`docs/WINDCHILL_CLASSIFICATION_REQUEST.md`) |

## Not run

- The full backend and frontend suites.
- The escape-point confirmation end to end in the browser (no quality approval key was used).
- A live CAPA write (`WINDCHILL_ESCAPE_WRITE_ENABLED` stays `false`).
- 00008 re-run with a confirmed escape point.
