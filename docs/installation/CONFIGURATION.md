# Configuring optional features

**Installing for the first time?** Follow [INSTALLATION.md](../../INSTALLATION.md): step 1.4 lists the values to collect and step 2.3 checks them. This page is for step 2.6: access from other computers, Windchill, and Ollama with the demo data. What one setting does and what to enter is in the [settings reference](SETTINGS_REFERENCE.md).

Keep the existing `.env.local` in an upgrade. Never replace it with a template or use `deploy/configure-eif.ps1 -Force`. After each change run `Check-EIF-Settings.cmd`, then Restart.

Optional evaluation data is separate from infrastructure configuration. The [Engineering ODS toolkit](../../deploy/standalone/engineering_ods/README.md) takes service URLs and token **environment-variable names** in its own JSON file. Never copy customer token values, `.env.local` or registration receipts into the toolkit archive. PostgreSQL/Neo4j passwords are not required by the API loader.

## Choose the deployment path first

| Scenario | Routing mode | Gateway URL / subscription key |
| --- | --- | --- |
| One workstation, browser on that machine | `local` | Leave both empty. No APIM setup is needed. |
| Private LAN, clients can reach each service | `local` | No APIM key. Configure reachable listeners, allowed frontend origins and network rules deliberately. |
| Remote browsers through APIM | `gateway` | Set the actual APIM gateway base; obtain a product subscription key separately. Follow [API gateway setup](API_GATEWAY_SETUP.md). |
| Customer reverse proxy | Depends on actual route topology | Use the configured proxy base/suffixes. A non-APIM proxy does not issue Azure subscription keys. |

For a first installation, guided `deploy/Setup-EIF.cmd` is the normal entry point. Advanced `deploy/configure-eif.ps1` creates root and frontend configuration without installing the application. `-GatewayUrl https://customer-nexus.azure-api.net` now sets root gateway routing as well as the public browser URL; it does not create the gateway or a key. Bootstrap private backend readiness and register the gateway before treating gateway-mode installation as complete.

## Where each setting is explained

All settings, their meaning, what to enter and who supplies it: [settings reference](SETTINGS_REFERENCE.md). Addresses and ports are in section 2, gateway and sign-in in section 5. One gateway path can be changed with `EIF_GATEWAY_<SERVICE>_PATH`, for example `EIF_GATEWAY_GRAPH_PATH=engineering/graph`, without `/api/v1`.

`frontend/.env.local` contains public settings only. Never put keys/passwords in `VITE_*` or `REACT_APP_*`. Root runtime routing takes precedence over older browser URL overrides; after changing root routing, restart the frontend launcher. Rebuild after source updates through the normal installer/updater. The frontend's Admin API access connection is separate from server configuration: follow its gateway subscription/application credential prompts when applicable.

## Examples (edit the existing root file privately)

Local workstation:

```dotenv
AUTH_MODE=token
EIF_ROUTING_MODE=local
EIF_SERVICE_HOST=127.0.0.1
EIF_API_GATEWAY_URL=
EIF_APIM_SUBSCRIPTION_KEY=
```

APIM after its APIs, connectivity and subscription are ready:

```dotenv
AUTH_MODE=token
EIF_ROUTING_MODE=gateway
EIF_API_GATEWAY_URL=https://customer-nexus.azure-api.net
EIF_APIM_SUBSCRIPTION_KEY=YOUR-ACTIVE-PRODUCT-SUBSCRIPTION-KEY
```

Keep the actual private listener, database and application credential settings; the gateway example does not replace them. A key from an Ollama API subscription may have no access to Engineering Intelligence Fabric APIs. Azure subscription GUID, APIM product key and application Admin key are three different values.

## Change and verify

1. Back up both configuration files and durable application data. Edit only the intended settings.
2. For a code/schema upgrade, run the repository-root `deploy/update-eif.ps1`; guided Setup is also supported. Existing configuration and records are retained. Use `deploy/configure-eif.ps1 -CheckExisting` for a read-only template comparison, not `-Force`.
3. The installer starts ten APIs and three workers. Gateway APIs, TLS proxies, subscriptions and product membership are separate infrastructure tasks; reimport changed OpenAPI after an application upgrade.
4. Token/PostgreSQL authentication: run `deploy/infra/windows/test-eif-browser-session.ps1 -EnvFile .env.local`; add `-Gateway` only for a configured gateway deployment.
5. Test from the intended client network: connect access, open an ontology, inspect a retained run, reconnect, download evidence and exercise streaming. Installation success alone does not establish customer gateway acceptance.

For missing optional settings, `deploy/configure-eif.ps1 -UpdateMissing` preserves existing values while adding template defaults; review those defaults before running features. It neither creates cloud infrastructure nor replaces existing keys.


## Windchill: turn it on

A new `.env.local` comes from `config/deployment.env.example`. That template keeps every Windchill write and agent switch off and holds no secrets, so on a fresh install the Windchill auto-pull does nothing until these lines are set. Edit the existing lines; do not add duplicates. Replace each `<...>` with the customer value. Real values never go into git or the release ZIP.

```dotenv
WINDCHILL_MCP_ENABLED=true
WINDCHILL_MCP_URL=<customer Windchill MCP URL, https>
WINDCHILL_MCP_APIM_HEADER=api-key
# Authentication, one of:
#   a) the MCP server signs in to Windchill itself
WINDCHILL_MCP_AUTH=mcp-managed
WINDCHILL_MCP_AUTH_ACKNOWLEDGED=true
#   b) EIF sends a Windchill service credential: WINDCHILL_MCP_AUTH=service-token, and set
#      WINDCHILL_MCP_SERVICE_TOKEN as a Windows environment variable (never in this file)
EIF_PLM_SOURCE_ID=windchill-prod
EIF_PLM_SOURCE_OWNER=<identity behind SPEED_EVENT_TOKEN>
# SPEED_EVENT_TOKEN: written by Setup near the top of .env.local; keep it, do not use the template placeholder

# Agents start on Windchill states (CAPA Investigation, CAPA Implementation, CR AI_PENDING, CR Resolved, CAPA Closure)
WINDCHILL_ORCHESTRATOR_ENABLED=true
# WRITES to Windchill: the EIF result fields. Set true only after the Windchill owner agrees
WINDCHILL_ATTRIBUTE_WRITE_ENABLED=false
# WRITES to Windchill: attaches the result files. Set true only after the Windchill owner agrees
WINDCHILL_ATTACH_ENABLED=false
WINDCHILL_OUTBOX_DIR=data/windchill/outbox
# Read affected parts and their BOM
WINDCHILL_BOM_ENABLED=true
# Approve EIF change requests automatically; false = a person approves in Change Control
WINDCHILL_AUTO_APPROVE=false
# Keep off: the escape point is copied into the CAPA by hand
WINDCHILL_ESCAPE_WRITE_ENABLED=false
```

If the customer API gateway needs a subscription key, set `WINDCHILL_MCP_APIM_KEY` as a Windows environment variable too.

Then, once per environment, with EIF running:

1. Register the PLM source: `python -m backend.windchill_mcp.setup_source --owner "<identity behind SPEED_EVENT_TOKEN>"`. It prints the `EIF_PLM_SOURCE_ID` to use.
2. Choose **Restart** (`deploy\infra\windows\manage-eif.ps1 -Action Restart`).

Start and Restart check these settings. If one is missing they print `Windchill auto-pull is on ... but was not started. Missing: ...`, naming the settings (never their values), and the rest of EIF keeps running. A running poller writes `Discovered n change(s)` every cycle to `logs\windows-services\windchill-poller.err.log`.

## Windchill ontology and decision merge

The Windchill ontology is built from the customer's own Windchill data, and EIF can merge it with the Decision ontology. Both are off by default and both produce drafts only. The ontology owner approves and applies them on **Ontology & Vocabularies**.

1. **Load the Decision ontology.** `Load-EIF-Demo.cmd` registers the shipped Decision ontology 1.1 (`data\ceim\ceim-decision-v1.1.ttl`) once and requests review. The owner approves and publishes it, starting from **Ontology stack**, then **Open**.
2. **Turn on the two steps.** Add these lines to `.env.local`, then Restart. Both need `ONTOLOGY_APPROVAL_TOKEN`.

   ```
   WINDCHILL_ONTOLOGY_REFRESH_ENABLED=true
   WINDCHILL_ONTOLOGY_MERGE_ENABLED=true
   ```
3. **What the poller does.**
   - **Building the Windchill ontology.** The poller records the Windchill types, attributes and links of every change it sends. On its first run it also reads the changes it sent before (read-only). It then registers the Windchill ontology as a draft in layer 3 of the ontology stack. It runs the same policy and quality checks as an engineering import, and registers again only when the content changes.
   - **Domains.** Each concept carries its domain from `config\windchill-ontology.json` (setting `WINDCHILL_ONTOLOGY_CONFIG`): product (AP242), or change (CEIM decision). A type or attribute that is not listed there is marked *unassigned* and named in the poller log. Map it in that file.
   - **Merge.** When the Windchill ontology or the Decision ontology has a new version, the poller prepares a merge preview. It appears in Change Control. The owner applies it on **Ontology & Vocabularies** in the alignment view, using merge mode.
4. **Check.** The poller log prints `Windchill ontology:` and `Ontology merge:` each cycle. Windchill changes also appear in OSLC as change requests (`/oslc/change-control/records?source=plm_changes`).

## Customer sandbox: Ollama and Engineering ODS acceptance

Install the complete reviewed customer ZIP using [the installation runbook](../../INSTALLATION.md); do not copy a workstation virtual environment, `.env.local`, runtime IDs or publication receipts. Provision PostgreSQL/Neo4j first. Keep the independent [ODS toolkit](../../deploy/standalone/engineering_ods/README.md) outside the application directory. Setup/upgrade do not install Ollama, download models or publish demo data.

1. Install/start the approved local Ollama server. Run `ollama list`; select exact installed generation and embedding tags. The model must pass structured-output checks for the default agent proposal mode. Native tool calling is a separate capability.
2. Edit the existing root `.env.local` privately, retaining customer database connections, artifact storage and credentials:

```dotenv
USE_LLM=ollama
USE_EMBEDDER=ollama
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_API_URL=
OLLAMA_CHAT_API_URL=
OLLAMA_API_KEY=
OLLAMA_DISCOVERY_ENABLED=true
OLLAMA_PROPOSAL_MODE=structured
COMPANION_LLM_ENABLED=true
ONTOLOGY_AGENT_LLM_ENABLED=true
```

For Ollama behind an API gateway (for example Azure APIM), use the gateway URL and key instead, and switch every agent and
the Companion to Ollama (offline sites have no cloud model):

```dotenv
OLLAMA_BASE_URL=https://<gateway-host>/ollama
OLLAMA_API_KEY=<gateway key>
OLLAMA_API_KEY_HEADER=api-key
OLLAMA_DISCOVERY_ENABLED=false
CI_LLM_PROVIDER=ollama
COMPANION_LLM_PROVIDER=ollama
OLLAMA_NUM_CTX=8192
```

Gateways usually expose only `/api/chat` and `/api/embed`, so discovery is off. `OLLAMA_NUM_CTX` is the context window sent
with each request; evidence beyond it is trimmed. Keep 8192 for llama3 (its maximum).

Set `LLM_MODEL_NAME` and `EMBED_MODEL_NAME` to the installed tags. Set `AGENTIC_MODEL_CONTEXT_TOKENS` to the verified allocated Ollama context; this application setting bounds requests but does **not** configure the Ollama server. Configure the server context separately and inspect `ollama ps` after loading the model. Do not assume the template's 32768-token budget is available on the customer machine. Keep `DT_AGENT_ENABLED=false` unless integrating an external DT execution gateway; it is not the local Ollama enablement switch. Optional `AGENT_MEMORY_ENABLED` controls graph-native conversation/mapping memory, not the existence of published historical engineering facts or PostgreSQL saved conversations. Assign customer-specific tenant/project/memory scope.

For a remote Ollama server use the approved HTTPS endpoint and `OLLAMA_REQUIRE_HTTPS=true`; set this flag to false for native local HTTP. Do not retain stale cloud/alternate Ollama route overrides. No OpenAI key or API gateway subscription is needed for native local Ollama.

3. From the release root, run the explicit inference diagnostics (bounded test prompts, no business tools executed):

```powershell
& '.\deploy\infra\windows\test-eif-ollama.ps1' -EnvFile '.env.local' -ProbeGeneration -ProbeChat -ProbeEmbeddings -ProbeProposal
& '.\deploy\manage-eif.ps1' -Action Restart -EnvFile '.env.local'
& '.\deploy\infra\windows\test-eif-browser-session.ps1' -EnvFile '.env.local'
```

Require each requested capability to pass. Model discovery alone is not agent readiness. Use Agent Control's explicit model capability probe before selecting native tool mode. Measure response time with the real evidence prompts on customer hardware.

4. Generate a new ODS artifact using customer-specific namespace/output settings; register, review and publish through the toolkit's explicit CR/CO stages. Use fresh IDs returned by that installation. Run `verify` and require exit 0 before opening the scenario.
5. Run the toolkit acceptance questions in Recommendations and Companion. Expand Evidence and supporting graph. Confirm historical option dispositions, current B evaluation, source identity and selected ontology. Ask the same-context follow-up, then inspect the saved turn in Memory insights. A past selection is not current authorization.
6. To demonstrate PostgreSQL ODS/analytics, complete the toolkit README's graph snapshot → semantic preparation → business mart → central product publication steps. Check units, source IRIs, immutable dataset/configuration and catalog delivery. Registering Turtle alone does not create those tables or a published product.

The bundled 45-record scenario reproduces the historical/current bearing decision story. It does not bundle the later 1,000-row attached inspection workbook, its conflicting plan limits, retained SWRL assessment or an already published analytics mart. Those require separately reviewed source artifacts and governed ingestion; do not present them as replicated by this toolkit.

Ollama references: [structured outputs](https://docs.ollama.com/capabilities/structured-outputs), [tool calling](https://docs.ollama.com/capabilities/tool-calling), [allocated context](https://docs.ollama.com/context-length).
