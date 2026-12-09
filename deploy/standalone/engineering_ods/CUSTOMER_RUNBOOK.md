# Engineering ODS demo: customer runbook

Scope: install and register the two authored Engineering ODS demo investigations in a customer environment, then take them through review, approval and publication. The data is authored demonstration data, not customer incident facts, and nothing in it is engineering-approved.

## 1. What you are installing

| Investigation | Config | Scenario | Assessment date | Questions |
| --- | --- | --- | --- | --- |
| Original bearing overheating investigation (INV-2026-031), with its 2024 historical 8D case | `config.example.json` | `scenario.json` | 2026-11-17 | `acceptance-questions.txt` |
| Follow-up investigation (INV-2026-044), which recalls INV-2026-031 | `config.2026-12-08.json` | `scenario-2026-12-08.json` | 2026-12-08 | `acceptance-questions-2026-12-08.txt` |

Each config has its own prefix, namespace and output folder, so each registers as a separate artifact.

## 2. Prerequisites

- Engineering Intelligence Fabric services running on the 80-series ports: ontology 8011, OSLC 8015, agentic 8012, data pipeline 8019. Check with `curl http://<host>:8011/openapi.json`. The ontology service title must read "EIF Ontology Service".
- Python 3.12 with the packages in `requirements.txt`. Test the install with `python -m unittest test_toolkit`. All 15 tests should pass.
- Operator tokens from the customer's secret store: a graph-read token and an ontology-approval token. Set them in the operator's session only. Never put them in a config file or in chat.
- The customer's approval owners named in section 4.

## 3. Generate and register

Use a copy of each config for the customer environment. Edit only the endpoints and the output folder, and keep the prefix and namespace unique to the customer.

```powershell
Set-Location '<path to>\deploy\standalone\engineering_ods'
powershell -ExecutionPolicy Bypass -File .\generate-demo-investigations.ps1 -Python '.\.venv\Scripts\python.exe'
Copy-Item config.example.json customer-original.json
Copy-Item config.2026-12-08.json customer-followup.json
# Edit both copies: ontology_api, oslc_api (80-series ports), output (a new folder per environment)
```

Set the tokens in the operator session, then register each investigation:

```powershell
$env:GRAPH_READ_TOKEN = '<from the customer secret store>'
$env:ONTOLOGY_APPROVAL_TOKEN = '<from the customer secret store>'
& .\.venv\Scripts\python.exe eif_ods.py --config customer-original.json register
& .\.venv\Scripts\python.exe eif_ods.py --config customer-followup.json register
```

Registration only creates the artifact. It does not approve, release or publish anything.

## 4. Review, approval and publication (owners act, not the operator)

Each step needs the person named for it. Do not run these commands as a blanket approval loop. Run one step at a time and check the result.

| Step | Command (per config) | Who acts |
| --- | --- | --- |
| Request review | `lifecycle --target in_review --reason '...'` | Operator |
| Review and approve the dataset | `lifecycle --target approved --reason '...'` | Assigned owner |
| Declare the release | `release` | Release authority |
| Submit for publication | `change --action submit --reason '...'` | Operator |
| Engineering review of the change | `change --action accept --reason '...'` | Assigned engineering reviewer |
| Authorize | `change --action authorize --reason '...'` | Assigned release authority |
| Execute the publication | `change --action execute --reason '...'` | Operator, after all approvals |
| Confirm | `verify --wait 300` | Operator |

Use the customer's approval matrix if it differs. Separation of duties applies.

## 5. Verify before the demo

```powershell
& .\.venv\Scripts\python.exe eif_ods.py --config customer-original.json verify
& .\.venv\Scripts\python.exe eif_ods.py --config customer-followup.json verify
```

Both should return `"verified": true` before you open the app.

## 6. Demo

1. Open Graph Explorer and select the original investigation. Work through `acceptance-questions.txt`.
2. Select the follow-up investigation. Work through `acceptance-questions-2026-12-08.txt`. Expected result: option E is the only feasible option, at USD 12/unit. Option F fails the outer-diameter and lead-time criteria.
3. Check Memory insights for the saved questions. The toolkit does not insert chat history or agent traces. Those appear only from real use of the app.

## 7. Troubleshooting

- **HTTP 404 on `register` or `verify`:** the saved `load-state.json` points at an ontology that is not on this server. Move that file aside (for example to `load-state.stale.json`), then register again. Keep the old file for reference.
- **HTTP 403:** the token lacks the required role for that step. Check the approval matrix. Do not switch to a different person's token.
- **"Artifact changed after registration":** the output was regenerated after registration. Generate into a new output folder and register that.
- **"Registration state belongs to another environment":** the config's endpoints differ from the ones saved in `load-state.json`. Use a separate output folder for each environment.
- **Retries:** the tool never retries writes automatically. If a write times out, check the artifact in the registry before running it again.

## 8. Limits

- The data is authored and not engineering-approved. SHACL conformance is not engineering approval.
- Model-assisted answers depend on the customer's configured LLM provider and its data-transfer policy.
- This runbook has not been run against a customer environment. Customer acceptance is still required.
