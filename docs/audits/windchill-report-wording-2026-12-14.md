# Windchill PDF report wording, 2026-12-14

Scope: the three PDF reports EIF attaches in Windchill (change impact assessment, CAPA investigation, CAPA solution options).

## Findings

| Finding | Correction |
|---|---|
| The conclusion came after purpose, identification and system numbers. | Section 1 is the conclusion: the decision, what is known, what is missing, what to do next. |
| The approvals table named a person for steps the site setting approved (`WINDCHILL_AUTO_APPROVE`). | Each approval keeps whether it was automatic. The report says so. Results written earlier say that this was not recorded. |
| The impact report did not name the change title, the changed parts or the products that contain them. | They are read with the linked records and shown in section 2. |
| A parts list line or a planned change was listed as a possible cause. | Such entries are not listed, and the report says which were left out. An option that rests only on one is named. |
| Unfilled agent text ("...", "how the effect is measured") was printed. | It is shown as "Not stated", and the option is named as having no proof of effect. |
| "0 of 6 checks met", "escape point not shown", field names such as `FolderLocation`, dates as stored. | Questions with answers, plain statements, words for field names. System identifiers are only in the last section. |
| Five changes with one title and one result filled a page. | Records with the same title, status and result share a row. |

## How it works

`backend/windchill_mcp/report_words.py` holds the wording. It uses recorded values only; no language model writes report text.
Agent drafts are quoted as they are, apart from unfilled text and status clauses that the report states itself.
A number without a unit is shown with "unit not recorded".

## Limits

- Reports already attached in Windchill keep their earlier wording. New results use the new wording.
- The quality of a cause or an option still depends on the agent's draft and on the records.
- The decision rules and the JSON result are unchanged, apart from the added fields `approvals[].automatic` and `linked_quality.change`, and the problem, lot, support and where-used of a linked CAPA.
