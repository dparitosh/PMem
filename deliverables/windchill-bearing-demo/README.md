# Windchill demo data — IM-1500 induction motor, rotor bearing investigation

The files contain the bearing-support decision scenario from the EIF demos: lot 24-117 overheating on the IM-1500 rev B rotor bearing assembly, the out-of-tolerance shaft seat, four corrective options with validations, the Option B recommendation and the historical case 8D-2024-017. They are generated from `deploy/standalone/engineering_ods/scenario.json` by `deploy/standalone/engineering_ods/windchill_export.py`. **All data is synthetic** demo data, not customer records.

Every object carries `EIF_SOURCE_ID`, the scenario record id, so EIF (OSLC/connector) can match each Windchill object to the record it already holds. `13_eif_identity_map.csv` lists the full mapping.

## What gets created

| Windchill object | Count | Examples |
|---|---|---|
| WTPart (Design view) | 7 | IM-1500 B (end item), ASM-ROT-1500 B, SHAFT-1500 B, HOUS-1500 B, BRG-6206-CN A, BRG-6206-C3 B, BRG-6306-CN A |
| WTPart (Manufacturing view) | 3 | ASM-ROT-1500, SHAFT-1500, BRG-6206-CN |
| BOM usage links | 4 design + 2 manufacturing | IM-1500 → ASM-ROT-1500 → shaft, housing, bearing |
| WTDocument | 29 | requirements, PMI, CAD reference, system-model context, process operations, QIF inspections, tests, validations, options, decision, lesson, historical 8D and options |
| Part–document links | 16 | Describe (CAD, PMI, requirements, system model), Reference (inspections, tests, operations, options) |
| Document–document links | 23 | inspection → PMI, option → validation, option → historical option, decision → option |
| Problem report | PR-2026-031 | bearing overheating investigation |
| Change request | CR-2026-031 | bearing corrective-action package |
| Change notice | CN-2026-031 | Option B (demo only: the scenario recommendation is not approved) |
| Affected / resulting objects, change links | 10 / 12 | PR → CR → CN, supporting evidence |

## Load order

| Step | File | Load as |
|---|---|---|
| 0 | `00_attribute_definitions.csv` | Create these attributes (IBAs) in Type and Attribute Management and add them to WTPart, WTDocument and the change types. Do this **before** loading |
| 1 | `01_parts.csv` | Parts. Design-view rows first, then the Manufacturing-view rows (new view versions of the same masters) |
| 2 | `02_bom_design.csv` | Part usage links, Design view |
| 3 | `03_bom_manufacturing.csv` | Part usage links, Manufacturing view |
| 4 | `04_documents.csv` | Documents (metadata only; attach content afterwards if needed) |
| 5 | `05_part_document_links.csv` | `Describe` = described-by link, `Reference` = references link |
| 6 | `06_document_links.csv` | Document dependency links; `comment` keeps the scenario relation name |
| 7 | `07_problem_reports.csv` | Problem report |
| 8 | `08_change_requests.csv` | Change request |
| 9 | `09_change_notices.csv` | Change notice |
| 10 | `10_change_affected_objects.csv` | Affected (and resulting) objects of each change object |
| 11 | `11_change_links.csv` | PR → CR (formalized by), CR → CN (addressed by), and reference documents |
| — | `12_lots.csv` | Reference only. Lots are carried as `EIF_LOT_NUMBER` on inspections and tests |
| — | `13_eif_identity_map.csv` | Reference for the EIF integration. Records not loaded as objects (lots, BOM lines, geometry, contexts) are listed as "not loaded" |

## Before loading — adjust to your site

1. **Container and folders.** Every row uses the product `IM-1500 Induction Motor` in organization `Demo Organization`, with folders under `/Default`. Create them, or change `SETTINGS` in the generator and regenerate.
2. **Lifecycle.** `Basic` / `INWORK` for parts and documents; change objects start `OPEN`. Change these to your site's templates if different.
3. **Loader column names.** The headers use Windchill object and attribute names (number, name, version, view, source, partType, defaultUnit, folderPath, lifecycleTemplate and so on). Windchill's load formats are release-specific. Map these columns to your loader:
   - **LoadFromFile (wt.load):** map each file to the matching handler in your release's `csvmapfile.txt` (part, part usage, document, described-by/reference links, change objects). Then convert with `windchill wt.load.util.CSV2XML` and load with `windchill wt.load.LoadFromFile`.
   - **Import from Spreadsheet / Windchill Bulk Migrator:** use the headers as the column mapping.
4. **Explicit versions.** Parts and documents load at their scenario revision (A or B). Allow loading of a non-initial revision, or load them as revision A and revise.
5. **CAD.** `CAD-SHAFT` is a WTDocument reference. Load the real model as an EPMDocument through Workgroup Manager if you have one.

Load into a test organization first and check the counts above against the Windchill search results.

## Running the EIF demo on the loaded records

1. Leave `EIF_STATUS` empty on load: EIF writes it (PENDING, FAILED, COMPLETED_...). It is an enumeration in Windchill.
2. Keep `EIF_SOURCE_ID = CHG-INV-031` on `CR-2026-031`. It links the change request to the EIF investigation, so the impact
   assessment and the RCA include the QIF measurements and tests; without it the disposition is `needs_evidence`.
3. Give `CR-2026-031` its affected objects (`10_change_affected_objects.csv`). A change request with none is reported as
   failed ("no affected objects") and is not assessed.
4. Move `CR-2026-031` to state `AI_PENDING` (display name AI PENDING). On the next poll (about 2 minutes) EIF records it,
   runs the impact agent and, after approval in Change Control, attaches the outcome JSON and PDF and sets `EIF_STATUS`.
   A change request in Open or Under Review starts nothing.
5. Start the Windchill review only after `EIF_STATUS` is `COMPLETED_IMPACT`: Windchill refuses EIF's attribute update while
   a review holds the object ("undergoing a review process").

## Regenerate

```powershell
cd PMem\deploy\standalone\engineering_ods
..\..\..\backend\.dt_venv\Scripts\python.exe windchill_export.py scenario.json ..\..\..\deliverables\windchill-bearing-demo
```
