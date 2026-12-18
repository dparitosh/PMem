# EIF settings: what to enter and why

This page explains all 265 settings of the root `.env.local`. It is part of installation step 2.3 in [INSTALLATION.md](../../INSTALLATION.md#step-23-check-your-settings). It is generated from `config/settings-catalog.txt`, the same source as the comments inside `.env.local`.

**You do not have to read all of it.** Setup asks for sections 1 and 3 and fills in the rest. Look up a setting here when `Check-EIF-Settings.cmd` names it, or when you turn on an optional feature.

| Who | Meaning |
| --- | --- |
| **You enter it** | No usable default. You get the value from the person named in the last column. |
| **Check the default** | A working default. Change it only if the last column says your site differs. |
| **Setup creates it** | Never type or copy it. |
| **Leave it** | Change it only when an error message or support names it. |

Change a setting: edit `.env.local`, double-click `Check-EIF-Settings.cmd`, then choose **Restart** in `deploy\Setup-EIF.cmd`. A default in brackets is an example; that setting is off until you remove `# ` in front of it.

## 1. Connections you must provide

Guided Setup asks for these. Get them from the database administrators before you start.

| Setting | Who | What it does | What to enter | Default |
| --- | --- | --- | --- | --- |
| `EIF_DATABASE_URL` | You enter it | Address and login of the PostgreSQL database where EIF keeps its records, approvals and keys. | Host, port, database, role and password from the database administrator. Write special characters of the password URL-encoded (@ as %40, # as %23). End with sslmode=require, or with sslmode=disable&gssencmode=disable on a private network without SSL. Never use the postgres administrator. | `postgresql://eif_app:<password>@<postgres-host>:5432/<database>?sslmode=require` |
| `EIF_DATABASE_SCHEMA` | You enter it | Schema inside that database that holds the EIF tables. | Exactly the schema name created in INSTALLATION.md step 1.3. Keep eif unless the administrator chose another name. | `eif` |
| `NEO4J_URI` | You enter it | Address of the Neo4j server that holds the knowledge graph. | From the Neo4j administrator. With TLS: neo4j+s://host or bolt+s://host. Without TLS (this computer or a trusted private network): bolt://host:7687. | `neo4j+s://<neo4j-host>` |
| `NEO4J_USER` | You enter it | Login EIF uses on Neo4j. | From the Neo4j administrator. A new Neo4j server starts with neo4j. | `eif_graph` |
| `NEO4J_PASS` | You enter it | Password of that Neo4j login. | From the Neo4j administrator. | `<password>` |
| `NEO4J_DATABASE` | You enter it | Which Neo4j database EIF reads and writes. | From the Neo4j administrator. Neo4j Community has one database, neo4j. | `ontology` |
| `NEO4J_TLS_MODE` | Check the default | Whether the Neo4j connection must be encrypted. | required with neo4j+s:// or bolt+s://; disabled with bolt:// or neo4j://. | `required` |
| `NEO4J_ENCRYPTED` | Check the default | Must agree with NEO4J_TLS_MODE. | true when NEO4J_TLS_MODE=required, false when it is disabled. | `true` |
| `NEO4J_TLS_VERIFY` | Leave it | Checks that the Neo4j certificate is genuine. | Keep true. Turning it off removes the protection. | `true` |
| `NEO4J_AUTH_MODE` | Leave it | Logs in to Neo4j with user and password. | Keep token. none is only for a private server that has no login. | `token` |
| `ARTIFACT_STORAGE` | You enter it | Folder for uploaded and published files. It must survive upgrades and be backed up with the databases. | A full path on a local disk with space for your files. Setup uses data\artifacts in the release folder. | `C:\EIF\data\artifacts` |
| `EIF_TENANT_ID` | You enter it | Short name of your company, stored with every record so that data of different customers stays separate. | Lower-case letters, digits and hyphens, for example acme. Do not change it later. Setup uses local. | `<customer-id>` |
| `EIF_PROJECT_ID` | You enter it | Short name of the project inside that company. | For example bearings. Do not change it later. Setup uses pmem. | `<project-id>` |
| `AGENT_MEMORY_SCOPE` | You enter it | Keeps agent memory of one project separate from another. | The two names above joined with a colon, for example acme:bearings. | `<customer-id>:<project-id>` |

## 2. Where people open EIF

Used on this computer only: change nothing here. Used from other computers: (1) find this server's address: run ipconfig and take the "IPv4 Address", for example 10.0.2.16; (2) enter it in EIF_SERVICE_HOST; (3) add http://<that address>:3000 to ALLOWED_ORIGINS, and any other name people type; (4) set EIF_BROWSER_AUTH_MODE=manual. Leave EIF's own addresses empty: EIF_FRONTEND_HOST, EIF_LOCAL_SERVICE_HOST and OSLC_BASE_URL here, and EIF_PLM_DATA_BASE and EIF_AGENTIC_BASE in section 4; EIF fills them in from EIF_SERVICE_HOST. The database, Neo4j, language model and Windchill addresses stay as they are. Then run Check-EIF-Settings.cmd and restart EIF.

| Setting | Who | What it does | What to enter | Default |
| --- | --- | --- | --- | --- |
| `ALLOWED_ORIGINS` | Check the default | Browser addresses that may use the EIF services. From an address that is missing here the page opens without data. | Every address people type in the browser, separated by commas: http:// or https://, the name or IP address, a colon and the port, with no path and no slash at the end. Keep the two 127.0.0.1 and localhost entries. Example for a server at 10.0.2.16: http://10.0.2.16:3000,http://127.0.0.1:3000,http://localhost:3000 | `http://127.0.0.1:3000,http://localhost:3000` |
| `EIF_FRONTEND_PORT` | Check the default | Port of the EIF web page. | Keep 3000 unless another program uses it. If you change it, change the port in ALLOWED_ORIGINS too. | `3000` |
| `EIF_FRONTEND_HOST` | Leave it | Network address the web page listens on. | Leave it empty: it follows EIF_SERVICE_HOST. | empty |
| `EIF_SERVICE_HOST` | Check the default | Network address the EIF services listen on. EIF's own addresses (Windchill reader, OSLC links, checks, demo) follow it, so this is the only place to enter the server address. | 127.0.0.1: only this computer can open EIF. The server's IPv4 address from ipconfig, for example 10.0.2.16: other computers can open EIF. 0.0.0.0 listens on every network card of this server; use it only behind a firewall that admits your internal network, and then also enter the server address in EIF_LOCAL_SERVICE_HOST. | `127.0.0.1` |
| `EIF_LOCAL_SERVICE_HOST` | Check the default | Address the browser uses to reach the services without a gateway. | Leave it empty: it follows EIF_SERVICE_HOST. Enter a value only when people use a name instead of the IP address (for example eif.company.local), or when EIF_SERVICE_HOST is 0.0.0.0. | empty |
| `EIF_LOCAL_SERVICE_BASE_PORT` | Leave it | First of the ten service ports (8010 to 8019). | Set it only when another program uses these ports. | (`8010`) |
| `OSLC_BASE_URL` | Check the default | Address other engineering tools use to read EIF links (OSLC). It is stored inside every published link. | Leave it empty: EIF uses the server address with port 8015. Behind a gateway: the gateway address of the OSLC API, for example https://gateway.example.com/oslc | empty |
| `EIF_BROWSER_AUTH_MODE` | Check the default | How a browser signs in to EIF. | local: the page signs in by itself, only in a browser on this server that opens 127.0.0.1. manual: each user pastes a key once in Admin; required when other computers open EIF. | `manual` |
| `EIF_LOCAL_BROWSER_WRITES` | Check the default | Whether the automatic local sign-in may also change data. Used only with EIF_BROWSER_AUTH_MODE=local. | true: the person at this server can use all functions. false: read only. | `false` |
| `EIF_LOCAL_SESSION_AUTHORITY_URL` | Leave it | Service that confirms the automatic local sign-in. Used only with EIF_BROWSER_AUTH_MODE=local. | Keep http://127.0.0.1:8011. Never a network address. | `http://127.0.0.1:8011` |

## 3. Language model

Needed for AI answers and recommendations; everything else works without it. Setup asks which one you use. Fill in one provider and leave the lines of the others commented.

| Setting | Who | What it does | What to enter | Default |
| --- | --- | --- | --- | --- |
| `USE_LLM` | Check the default | Which language model provider EIF uses. | ollama (own server, works offline), openai, mistral, anthropic, aoi or azure. | `ollama` |
| `LLM_MODEL_NAME` | Check the default | Ollama model that writes answers. | The exact name shown by "ollama list" on the Ollama server. | `llama3:latest` |
| `EMBED_MODEL_NAME` | Check the default | Ollama model used for searching documents. | The exact name shown by "ollama list". | `nomic-embed-text:latest` |
| `OLLAMA_BASE_URL` | Check the default | Address of the Ollama server. | Keep it when Ollama runs on this computer. Otherwise the address from its administrator, without /api/chat at the end. | `http://127.0.0.1:11434` |
| `OLLAMA_API_KEY` | Check the default | Key for an Ollama server behind a gateway. | Empty for a plain Ollama server. Otherwise the key from the gateway team. | empty |
| `OLLAMA_API_KEY_HEADER` | Check the default | Name of the header that carries that key. | Ask the gateway team: api-key, Ocp-Apim-Subscription-Key or Authorization. | `api-key` |
| `OLLAMA_DISCOVERY_ENABLED` | Check the default | Lets EIF ask Ollama which models are installed. | true for a plain Ollama server. false behind a gateway that offers only /api/chat and /api/embed. | `true` |
| `OLLAMA_REQUIRE_HTTPS` | Check the default | Refuses an Ollama address without encryption. | false for Ollama on this computer; true for a remote server with https. | `false` |
| `COMPANION_LLM_ENABLED` | Check the default | Lets the Knowledge Companion write its answers with the model. | true once the model works. Setup sets it when you choose a provider. | `false` |
| `ONTOLOGY_AGENT_LLM_ENABLED` | Check the default | Lets the ontology agents ask the model for review suggestions. They never approve anything. | true once the model works. Setup sets it when you choose a provider. | `false` |
| `AGENTIC_MODEL_CONTEXT_TOKENS` | Check the default | Largest request EIF sends to the model. | Keep 32768 with Ollama: OLLAMA_NUM_CTX sets the model window and EIF shortens evidence to fit it. The limit counts bytes, so a low value such as 8192 refuses ordinary questions. For other providers: at most the context window of the model. | `32768` |
| `OLLAMA_NUM_CTX` | Check the default | Context window requested from Ollama. Longer evidence is shortened to fit. | Keep 8192 for llama3. Higher only for a model and server that support it. | (`8192`) |
| `OLLAMA_NUM_CTX_MAX` | Leave it | Upper limit for OLLAMA_NUM_CTX. | Raise it together with OLLAMA_NUM_CTX. | (`8192`) |
| `OLLAMA_KEEP_ALIVE` | Check the default | Keeps the model loaded, so that the first answer after a pause is not slow. | 30m, 2h, or -1 for always. It uses memory on the Ollama server. | (`30m`) |
| `OLLAMA_PROPOSAL_MODE` | Leave it | How agents receive structured answers. | Keep structured. native only for a model with proven tool calling. | `structured` |
| `OLLAMA_STREAMING_ENABLED` | Leave it | Shows answers while they are written. | Keep false behind a gateway. | `false` |
| `OLLAMA_API_URL` | Leave it | Full address of one Ollama operation, for a gateway that does not use the standard paths. | Empty. Use it instead of OLLAMA_BASE_URL only when the gateway team gives such an address. | empty |
| `OLLAMA_CHAT_API_URL` | Leave it | Separate address for chat requests. | Empty, unless the gateway team gives one. | empty |
| `OPENAI_API_KEY` | Check the default | Key for OpenAI. | From your OpenAI account. Only with USE_LLM=openai. | (`<your-openai-key>`) |
| `OPENAI_MODEL` | Check the default | OpenAI model. | A model id enabled for your account. | (`<model-id>`) |
| `OPENAI_EMBED_MODEL` | Check the default | OpenAI model for document search. | Keep, and set EMBEDDING_VECTOR_DIMENSIONS=1536. | (`text-embedding-3-small`) |
| `OPENAI_BASE_URL` | Leave it | Address of OpenAI. | Only for a compatible server of your own. | (`https://api.openai.com/v1`) |
| `OPENAI_REASONING_EFFORT` | Leave it | How long a reasoning model thinks. | low, medium or high, for models that support it. | (`low`) |
| `MISTRAL_API_KEY` | Check the default | Key for Mistral. | From your Mistral account. Only with USE_LLM=mistral. | (`<your-mistral-key>`) |
| `MISTRAL_MODEL` | Check the default | Mistral model. | A model id enabled for your account. | (`<model-id>`) |
| `MISTRAL_EMBED_MODEL` | Check the default | Mistral model for document search. | Keep, and set EMBEDDING_VECTOR_DIMENSIONS=1024. | (`mistral-embed`) |
| `MISTRAL_BASE_URL` | Leave it | Address of Mistral. | Keep. | (`https://api.mistral.ai/v1`) |
| `ANTHROPIC_API_KEY` | Check the default | Key for Anthropic. | From your Anthropic account. Only with USE_LLM=anthropic. Anthropic has no search model, so set USE_EMBEDDER to another provider. | (`<your-anthropic-key>`) |
| `ANTHROPIC_MODEL` | Check the default | Anthropic model. | A model id enabled for your account. | (`<model-id>`) |
| `ANTHROPIC_BASE_URL` | Leave it | Address of Anthropic. | Keep. | (`https://api.anthropic.com`) |
| `AOI_BASE_URL` | Check the default | Address of the AOI adapter. | See docs/installation/AOI_GATEWAY.md. Only with USE_LLM=aoi. | (`http://127.0.0.1:8020/v1`) |
| `AOI_MODEL` | Leave it | Model name offered by the AOI adapter. | Keep. | (`aoi-chat`) |
| `AOI_GATEWAY_TOKEN` | Check the default | Key shared by EIF and the AOI adapter. | The AOI_GATEWAY_TOKEN value of the adapter, at least 32 characters. | (`<same-token-as-the-adapter>`) |
| `USE_EMBEDDER` | Check the default | Provider for document search when it differs from USE_LLM. | Leave it out to use the same provider. | (`ollama`) |
| `EMBEDDING_VECTOR_DIMENSIONS` | Check the default | Size of the search vectors. It must match the search model, or document search fails. | 768 for nomic-embed-text, 1536 for text-embedding-3-small, 1024 for mistral-embed. | (`768`) |
| `CI_LLM_PROVIDER` | Check the default | Different provider for the change impact and root cause agents. | Leave it out to follow USE_LLM. | (`ollama`) |
| `COMPANION_LLM_PROVIDER` | Check the default | Different provider for Companion answers. | Leave it out to follow USE_LLM. | (`ollama`) |
| `COEM_LLM_PROVIDER` | Leave it | Different provider for drafting business rules. | Leave it out to follow USE_LLM. | (`ollama`) |

## 4. Optional: Windchill

Skip this block when you do not connect Windchill. The order of work is in docs/installation/CONFIGURATION.md, "Windchill: turn it on".

| Setting | Who | What it does | What to enter | Default |
| --- | --- | --- | --- | --- |
| `WINDCHILL_MCP_ENABLED` | Check the default | Turns the Windchill connection on. | true when the other values in this block are complete. | `false` |
| `WINDCHILL_MCP_URL` | Check the default | Address of the Windchill connection service (MCP). | From the Windchill or gateway team. It starts with https:// | empty |
| `WINDCHILL_MCP_APIM_HEADER` | Check the default | Name of the header that carries the gateway key. | Ask the gateway team: api-key or Ocp-Apim-Subscription-Key. | `api-key` |
| `WINDCHILL_MCP_APIM_KEY` | Check the default | Gateway key for that address. | From the gateway team. Set it as a Windows environment variable, not in this file. | (`configure-locally-never-commit-a-real-key`) |
| `WINDCHILL_MCP_AUTH` | Check the default | Who signs in to Windchill. | service-token: EIF sends a Windchill service login. mcp-managed: the connection service signs in by itself. Ask the Windchill team. | `service-token` |
| `WINDCHILL_MCP_AUTH_ACKNOWLEDGED` | Check the default | Your confirmation that the connection service checks Windchill rights itself. | true, only together with WINDCHILL_MCP_AUTH=mcp-managed. | `false` |
| `WINDCHILL_MCP_SERVICE_TOKEN` | Check the default | Windchill service login, for service-token. | From the Windchill team. Set it as a Windows environment variable, not in this file. | (`configure-locally-never-commit-a-real-token`) |
| `EIF_PLM_SOURCE_ID` | Check the default | Name under which EIF records Windchill changes. | The name printed by setup_source (CONFIGURATION.md), for example windchill-prod. | empty |
| `EIF_PLM_SOURCE_OWNER` | Check the default | Person or account responsible for that source. | The identity that belongs to SPEED_EVENT_TOKEN. | empty |
| `EIF_PLM_DATA_BASE` | Check the default | Address of the EIF service that records the changes. | Leave it empty: EIF uses EIF_SERVICE_HOST with port 8019. Enter an address only when that service runs on another server. | empty |
| `EIF_AGENTIC_BASE` | Check the default | Address of the EIF agent service that the Windchill reader calls. | Leave it empty: EIF uses EIF_SERVICE_HOST with port 8012. Enter an address only when that service runs on another server. | empty |
| `WINDCHILL_ORCHESTRATOR_ENABLED` | Check the default | Starts the agents when a CAPA or change reaches the right state. | true to let agents work by themselves. This alone writes nothing to Windchill. | `false` |
| `WINDCHILL_ONTOLOGY_REFRESH_ENABLED` | Check the default | Keeps the Windchill ontology in step with the Windchill data EIF ingests: a new draft when new types, attributes or links appear. | true to let the orchestration register the drafts; a person still approves them. Needs ONTOLOGY_APPROVAL_TOKEN. | `false` |
| `WINDCHILL_ONTOLOGY_CONFIG` | Check the default | The domain (product or change) and the AP242 or decision-ontology match of each Windchill type, attribute and link. | Keep. Anything in the data that is not listed is marked unassigned and logged. | `config/windchill-ontology.json` |
| `WINDCHILL_INSTANCE_LINK_ENABLED` | Check the default | Each poller cycle sends the Windchill parts, BOM and changes to an import and asks for a link preview against WINDCHILL_INSTANCE_LINK_ONTOLOGY. Links are only proposed; a person approves them. | Turn on after the ontology is published. | `false` |
| `WINDCHILL_INSTANCE_LINK_ONTOLOGY` | Check the default | The published ontology (its id from Ontology & Vocabularies) that Windchill instances are linked to. | Use the approved merged Windchill ontology. | empty |
| `WINDCHILL_ONTOLOGY_MERGE_ENABLED` | Check the default | Prepares a merge of the Windchill ontology with the decision ontology when either has a new version. | true to let the orchestration prepare the merge; a person still applies it on the Ontology page. Needs ONTOLOGY_APPROVAL_TOKEN. | `false` |
| `WINDCHILL_ONTOLOGY_MERGE_FAMILIES` | Check the default | Ontologies to merge, by their name on the ontology stack, separated by semicolons. | Leave it empty for the Windchill AP242 alignment and the Decision ontology. | empty |
| `OSLC_PLM_MAX_EVENTS` | Check the default | How many retained Windchill events OSLC reads to build its Windchill change and part resources (one per change, one per part). | Keep 5000. Raise it only when Change Control shows fewer Windchill changes than Windchill has. | `5000` |
| `SUMMARY_LLM_RETRIES` | Check the default | How many times the learning agent sends a rejected summary report back to the model with the reasons (missing sections, unknown evidence). | Keep 2. 0 to 5; each retry is one more model call. | `2` |
| `AGENT_HANDOFFS_CONFIG` | Check the default | Agentic control in the IIF form: which agents each orchestrator agent may hand work to, and the tag of each agent. | Keep. A handoff never bypasses approval; the receiving agent keeps its own approval and data-changing rules. | `config/agent-handoffs.json` |
| `EIF_ONTOLOGY_BASE` | Check the default | Address of the EIF ontology service that the Windchill reader calls. | Leave it empty: EIF uses EIF_SERVICE_HOST with port 8011. Enter an address only when that service runs on another server. | empty |
| `WINDCHILL_BOM_ENABLED` | Check the default | Adds the affected parts and their product structure to each change. | true for a full impact analysis. It only reads Windchill. | `false` |
| `WINDCHILL_ATTRIBUTE_WRITE_ENABLED` | Check the default | WRITES to Windchill: the EIF result fields on CAPAs and changes. | true only after the Windchill owner agrees. | `false` |
| `WINDCHILL_ATTACH_ENABLED` | Check the default | WRITES to Windchill: attaches the result report to the record. | true only after the Windchill owner agrees. false: a Windchill job collects the files from WINDCHILL_OUTBOX_DIR. | `false` |
| `WINDCHILL_ESCAPE_WRITE_ENABLED` | Check the default | WRITES to Windchill: the confirmed escape point into the CAPA description. | Keep false and copy it by hand, unless the Windchill owner agrees. | `false` |
| `WINDCHILL_AUTO_APPROVE` | Check the default | Approves incoming Windchill changes in EIF without a person. | Keep false so that a person approves in Change Control. | `false` |
| `WINDCHILL_OUTBOX_DIR` | Check the default | Folder for the result files. | Keep, or enter the shared folder the Windchill job reads. | `data/windchill/outbox` |
| `WINDCHILL_MCP_POLL_SECONDS` | Leave it | How often EIF looks for changes, in seconds. | Keep. | `120` |
| `WINDCHILL_MCP_DISCOVER_SINCE` | Check the default | How far back the first run looks. | A UTC time. Leave it out for the last 7 days. | (`2026-12-01T00:00:00Z`) |
| `WINDCHILL_MCP_CHANGE_NUMBERS_FILE` | Leave it | Text file with change numbers to read, one per line. | Empty: EIF finds changed records by itself. | empty |
| `WINDCHILL_ATTACH_OBJECT_TYPE` | Leave it | Type of record the report is attached to. | Keep CR. Others: CN, PR, CAPA, NC. | `CR` |
| `WINDCHILL_LOOKUP_TIMEOUT` | Leave it | Longest wait for one Windchill question, in seconds. | Keep, or up to 300 for a slow server. | `60` |
| `WINDCHILL_STATES_RCA` | Check the default | CAPA state that starts the root cause agent. | Only when your Windchill uses other state names. Separate several names with commas. | (`INVESTIGATION`) |
| `WINDCHILL_STATES_SOLUTION` | Check the default | CAPA state that starts the solution agent. | Only when your Windchill uses other state names. | (`PLAN`) |
| `WINDCHILL_STATES_IMPACT` | Check the default | Change state that starts the impact agent. | Only when your Windchill uses other state names. | (`AI_PENDING`) |
| `WINDCHILL_STATES_CHANGE_SUMMARY` | Check the default | Change state that starts the change summary. | Only when your Windchill uses other state names. | (`RESOLVED`) |
| `WINDCHILL_STATES_CAPA_SUMMARY` | Check the default | CAPA states that start the CAPA summary. | Only when your Windchill uses other state names. | (`CLOSURE,CLOSED`) |
| `WINDCHILL_EIF_RCA_STATUS` | Leave it | Value written to EIF_STATUS after a root cause analysis. | It must exist in the Windchill value list. | (`COMPLETED_INVESTIGATION`) |
| `WINDCHILL_EIF_SOLUTION_STATUS` | Leave it | Value written to EIF_STATUS after a solution. | It must exist in the Windchill value list. | (`COMPLETED_IMPLEMENTATION`) |
| `WINDCHILL_EIF_IMPACT_STATUS` | Leave it | Value written to EIF_STATUS after an impact assessment. | It must exist in the Windchill value list. | (`COMPLETED_IMPACT`) |
| `WINDCHILL_AGENT_MAX_ATTEMPTS` | Leave it | How often a failed agent run is repeated per record edit. | Keep. | (`3`) |
| `WINDCHILL_AGENT_CYCLE_SECONDS` | Leave it | Time one poller cycle may spend starting Windchill quality agents; records not started run on the next cycle. 0 means no limit. | Keep. Raise it when the model is fast and many records wait. | (`900`) |
| `ALLOW_INSECURE_INTERNAL_HTTP` | Check the default | Allows the Windchill reader to send its keys over http to a private address other than EIF itself. | Not needed for EIF's own services, 127.0.0.1 or https. true only when WINDCHILL_MCP_URL is plain http on a private address of a trusted network. | (`false`) |
| `EIF_OSLC_BASE` | Check the default | Address of the EIF link service used by the Windchill reader. | Leave it out: EIF uses EIF_SERVICE_HOST with port 8015. Enter an address only when that service runs on another server. | (`http://127.0.0.1:8015`) |

## 5. Optional: access through a gateway or company sign-in

Skip this block when people open EIF on this computer or the same private network. See docs/installation/API_GATEWAY_SETUP.md.

| Setting | Who | What it does | What to enter | Default |
| --- | --- | --- | --- | --- |
| `EIF_ROUTING_MODE` | Check the default | How the browser reaches the services. | local: directly. gateway: through your API gateway. | `local` |
| `EIF_API_GATEWAY_URL` | Check the default | Address of the gateway. | Only for gateway, from the gateway team, for example https://customer-nexus.azure-api.net. Not the EIF page, the developer portal or the Ollama address. | empty |
| `EIF_APIM_SUBSCRIPTION_KEY` | Check the default | Azure API Management key for the EIF services. | Only when that gateway asks for one. It is not the Azure subscription ID and not an EIF key. | empty |
| `AUTH_MODE` | Check the default | How callers prove who they are. | Keep token. entra: company sign-in forwarded by a gateway. disabled: only for a demonstration on one computer. | `token` |
| `EIF_TRUSTED_GATEWAY_IPS` | Check the default | Gateway addresses that may forward a company sign-in. | Only with AUTH_MODE=entra: the private IP addresses, separated by commas. | empty |
| `EIF_ALLOW_INSECURE_LOCAL_AUTH` | Leave it | Safety lock for AUTH_MODE=disabled. | Keep false. | `false` |
| `EIF_REQUIRE_TOKEN_ACTOR` | Check the default | Demands a named person for every key. | true when approvals must be traceable to a person. Then set &lt;KEY NAME&gt;_ACTOR for each key. | `false` |
| `EIF_TOKEN_EXPIRES_AT` | Check the default | End date of all keys. | Empty: no end date. Otherwise a UTC time such as 2027-12-31T00:00:00Z. | empty |

## 6. Optional: other features

All are off or have a working default. Read only the lines of a feature you want.

| Setting | Who | What it does | What to enter | Default |
| --- | --- | --- | --- | --- |
| `SMRL_SOURCE_DIR` | Check the default | Folder with your licensed ISO schemas, for AP242 and AP239 files. | The folder that contains data. Leave it empty if you do not import these files. | empty |
| `QIF_SOURCE_DIR` | Leave it | Your own QIF 3.0 schemas instead of the supplied ones. | Empty uses the supplied schemas. | empty |
| `QIF_SCHEMA_DIR` | Leave it | Your own QIF workflow reference folder. | Empty uses the supplied one. | empty |
| `EIF_REQUIRE_STANDARD_SCHEMAS` | Check the default | Stops the installation when a standard schema is missing. | true for sites that must have AP242 and QIF. | `false` |
| `XSD_REMOTE_SCHEMA_ENABLED` | Check the default | Lets EIF download a public schema that an import refers to. | false for a site without internet; then supply the complete schema folder. | `true` |
| `XSD_REMOTE_SCHEMA_HOSTS` | Check the default | Limits those downloads to named hosts. | Host names separated by commas. | (`www.w3.org,standards.iso.org`) |
| `AGENT_MEMORY_ENABLED` | Check the default | Lets agents remember conversations and approved mappings. | true if wanted. It uses the Neo4j database and AGENT_MEMORY_SCOPE. | `false` |
| `AGENT_MEMORY_RETENTION_DAYS` | Check the default | Days that conversations are kept. | Follow your company rule, 1 to 3650. | `30` |
| `CI_ENABLED` | Check the default | Shows Change Impact. | false hides it. | (`true`) |
| `COEM_WORKBENCH_ENABLED` | Check the default | Shows the Golden Configuration page. | false hides it. | (`true`) |
| `EIF_PLUGINS_ENABLED` | Check the default | Adds the agents of these plug-ins. | Plug-in names separated by commas. | (`eif-mbse,computer-oem-npi`) |
| `MBSE_PLUGIN_URL` | Check the default | Address of the MBSE plug-in. | Only with eif-mbse. | (`http://127.0.0.1:8180`) |
| `MBSE_PLUGIN_TOKEN` | Check the default | Key of the MBSE plug-in. | From the plug-in installation. | (`<from-the-mbse-plug-in>`) |
| `COEM_VIEWER_URL` | Leave it | Address of the rule viewer. | Keep. | (`http://127.0.0.1:8190`) |
| `EIF_REST_ALLOWED_HOSTS` | Check the default | External data services that EIF may read. | Exact host names separated by commas. Empty: none. | empty |
| `EIF_REST_SECRET_PLM` | Check the default | Key for such a data service. PLM is an example; choose your own ending. | From the owner of the service. In Admin, enter only this setting name. | (`configure-locally-never-commit-a-real-key`) |
| `OSLC_REMOTE_ENABLED` | Check the default | Reads links from another OSLC tool. | true together with OSLC_REMOTE_BASE_URL. | `false` |
| `OSLC_REMOTE_BASE_URL` | Check the default | Address of that tool. | From its administrator: the OSLC root address. | empty |
| `OSLC_REMOTE_TOKEN` | Check the default | Key for that tool. | From its administrator. | empty |
| `OSLC_PROVIDER_APPROVALS_ENABLED` | Check the default | Takes approvals from a PLM system. | true only with an agreed adapter and the two settings below. | `false` |
| `OSLC_APPROVAL_PROVIDER_ID` | Check the default | Name of that PLM system. | Agreed with the PLM team. | empty |
| `OSLC_APPROVAL_COLLECTION_PATH` | Check the default | Path of its approval list. | A relative path, for example integration/eif/approvals. | empty |
| `OSLC_OUTCOME_RECEIPT_PROVIDER_ID` | Check the default | PLM system that confirms it received a result. | Agreed with the PLM team. Empty: not used. | empty |
| `OSLC_OUTCOME_RECEIPT_ACTOR` | Check the default | Account that gives that confirmation. | From the PLM team. | empty |
| `OSLC_OUTCOME_RECEIPT_COLLECTION_PATH` | Check the default | Path of those confirmations. | A relative path. | empty |
| `DT_AGENT_ENABLED` | Check the default | Uses an external digital twin service. It is not needed for the language model. | true together with the two settings below. | `false` |
| `DT_AGENT_GATEWAY_URL` | Check the default | Address of that service. | From its administrator. It starts with https:// | empty |
| `DT_AGENT_GATEWAY_TOKEN` | Check the default | Key of that service. | From its administrator. | empty |
| `DOCUMENT_OCR_PROVIDER` | Check the default | Reads text in scanned documents. | auto uses an installed Tesseract or EasyOCR. | `auto` |
| `DOCUMENT_OCR_LANGUAGES` | Check the default | Languages of the scans. | Language codes installed in the OCR program, for example en,de. | `en` |
| `DOCUMENT_EASYOCR_MODEL_DIR` | Leave it | Folder with EasyOCR models. | Only when EasyOCR is installed. | `C:\EIF\models\easyocr` |
| `DOCUMENT_EASYOCR_ALLOW_DOWNLOAD` | Leave it | Lets EasyOCR download its models. | Keep false for a site without internet. | `false` |
| `DOCUMENT_OCR_GPU` | Leave it | Uses the graphics card for OCR. | Keep false without a supported card. | `false` |
| `DOCUMENT_MAX_OCR_PAGES` | Leave it | Most pages read per document. | Keep. | `100` |
| `EIF_SPARK_ENABLED` | Leave it | Uses Apache Spark for very large data jobs. | Keep false; all normal jobs run without Spark. Otherwise see config/spark.env.example. | `false` |
| `EIF_SPARK_NEO4J_ENABLED` | Leave it | Spark connection to Neo4j. | Keep false. | `false` |
| `EIF_SPARK_POSTGRES_ENABLED` | Leave it | Spark connection to PostgreSQL. | Keep false. | `false` |
| `EIF_SPARK_POSTGRES_DRIVER_JAR` | Leave it | PostgreSQL driver file for Spark. | Only with Spark. | `C:\EIF\drivers\postgresql-42.7.13.jar` |
| `EIF_PIPELINE_SCHEDULER_ENABLED` | Leave it | Starts data jobs by timetable. | Keep false; people start the jobs. | `false` |
| `EIF_REPORT_REFRESH_ENABLED` | Check the default | Refreshes the reports in config/report-refresh.json on their timetable: new snapshot, prepared records, reporting tables. A reporting model approved once is carried to each refresh while its definition is unchanged. | Turn on after the first report of each source is approved. | `false` |
| `ANALYTICS_HISTORY_ENABLED` | Check the default | Keeps the history of the ontology properties that analytics profiles list under "history" (for example Windchill change and CAPA state): versions and value changes, so reports show time in each value and the backlog on any past date. Loads only what is new. | Turn on with the sources the profiles name. | `false` |
| `ANALYTICS_HISTORY_MINUTES` | Leave it | How often the analytics history load runs, in minutes (1 to 1440). | Keep 15. | `15` |
| `ANALYTICS_PROFILES_DIR` | Leave it | Folder of analytics profiles whose history sections are loaded. | Keep. | `config/analytics-profiles` |
| `REPORT_REFRESH_CONFIG` | Leave it | Which reports refresh, from which source, under which approved model name, and how often. | Keep. | `config/report-refresh.json` |
| `CI_INVESTIGATION_SCENARIO` | Leave it | Investigation file used instead of the knowledge graph. | Leave it out. Only for a site without a graph. | (empty) |
| `CI_INVESTIGATION_SCENARIO_DIR` | Leave it | Folder with more such files. | Leave it out. | (empty) |
| `EIF_DEPLOYMENT_ID` | Check the default | Name of this installation in the release certificate. | Only for deploy/certify-eif-release.ps1. | (`<site-name>`) |
| `EIF_NODEJS_DIR` | Check the default | Folder of Node.js. | Only when Setup does not find an installed Node.js. | (`C:\Tools\nodejs`) |
| `EIF_REASONER_JAVA` | Check the default | Java program for ontology consistency checks. | Only when those checks do not find an installed Java. | (`C:\Program Files\Java\jdk-21\bin\java.exe`) |

## 7. Keys that Setup creates

You do not enter anything here. Each key allows one kind of work. Keep this file private and back it up: an upgrade needs the same keys.

| Setting | Who | What it does | What to enter | Default |
| --- | --- | --- | --- | --- |
| `ADMIN_API_KEY` | Setup creates it | Master key of the administrator. Paste it in Admin to connect a browser that does not sign in by itself. | Created by Setup. Give it to the EIF administrator only. | created |
| `GRAPH_READ_TOKEN` | Setup creates it | Reading data. | Created by Setup. Do not edit or share. | created |
| `CHANGE_CONTROL_READ_TOKEN` | Setup creates it | Reading approved corrections between EIF services. | Created by Setup. Do not edit or share. | created |
| `INGESTION_WRITE_TOKEN` | Setup creates it | Importing files. | Created by Setup. Do not edit or share. | created |
| `GRAPH_PUBLICATION_TOKEN` | Setup creates it | Publishing to the knowledge graph. | Created by Setup. Do not edit or share. | created |
| `ONTOLOGY_APPROVAL_TOKEN` | Setup creates it | Approving ontologies. | Created by Setup. Do not edit or share. | created |
| `VOCABULARY_APPROVAL_TOKEN` | Setup creates it | Approving vocabulary. | Created by Setup. Do not edit or share. | created |
| `AGENTIC_APPROVAL_TOKEN` | Setup creates it | Approving agent work. | Created by Setup. Do not edit or share. | created |
| `DATA_PRODUCT_APPROVAL_TOKEN` | Setup creates it | Approving data products. | Created by Setup. Do not edit or share. | created |
| `DATA_JOB_APPROVAL_TOKEN` | Setup creates it | Approving data jobs. | Created by Setup. Do not edit or share. | created |
| `DATA_JOB_EXECUTION_TOKEN` | Setup creates it | Running approved data jobs. | Created by Setup. Do not edit or share. | created |
| `CEIM_PUBLISH_APPROVAL_TOKEN` | Setup creates it | Approving publication of engineering data. | Created by Setup. Do not edit or share. | created |
| `CEIM_RESOLUTION_APPROVAL_TOKEN` | Setup creates it | Approving the merge of duplicate records. | Created by Setup. Do not edit or share. | created |
| `SPEED_PATH_APPROVAL_TOKEN` | Setup creates it | Approving a PLM source such as Windchill. | Created by Setup. Do not edit or share. | created |
| `SPEED_EVENT_TOKEN` | Setup creates it | Recording changes from a PLM source such as Windchill. | Created by Setup. Do not edit or share. | created |
| `SPARQL_FEDERATION_APPROVAL_TOKEN` | Setup creates it | Approving queries to other graphs. | Created by Setup. Do not edit or share. | created |
| `ARTIFACT_RETENTION_APPROVAL_TOKEN` | Setup creates it | Approving the deletion of old files. | Created by Setup. Do not edit or share. | created |
| `CATALOG_SERVICE_TOKEN` | Setup creates it | Updating the data catalogue. | Created by Setup. Do not edit or share. | created |
| `EIF_CREDENTIAL_STORE` | Leave it | Where keys are checked. | Keep postgres. | `postgres` |

## 8. Technical limits

Leave these alone. Change one only when an error message or support names it, then restart EIF.

| Setting | Who | What it does | What to enter | Default |
| --- | --- | --- | --- | --- |
| `CI_WORKFLOW_MAX_RETRIES` | Leave it | Retries of a change analysis step. | Keep. | (`3`) |
| `CI_WORKFLOW_BACKOFF_SECONDS` | Leave it | Pause before such a retry, in seconds. | Keep. | (`0.5`) |
| `CI_WORKFLOW_MAX_REVISIONS` | Leave it | Revisions of a conflicting plan before a person decides. | Keep. | (`2`) |
| `CI_MAX_OPTIMALITY_GAP` | Leave it | Largest accepted distance from the best plan (0.02 is 2 percent). | Keep. | (`0.02`) |
| `CI_PROFILE_STORE` | Leave it | File with approved field mappings for investigations. | Keep, and include it in your backup. | (`data/change-impact/profiles.json`) |
| `WINDCHILL_ATTRIBUTE_PROFILE_STORE` | Leave it | File with approved Windchill part attribute profiles for root cause analysis. | Keep, and include it in your backup. | (`data/windchill/attribute-profiles.json`) |
| `RCA_LLM_MAX_OUTPUT_TOKENS` | Leave it | Longest root cause draft, in tokens. | Keep. | (`8000`) |
| `COMPANION_MAX_OUTPUT_TOKENS` | Leave it | Longest Companion answer, in tokens (128 to 4096). | Raise it when answers are cut off. | (`768`) |
| `COMPANION_CITATION_MODE` | Check the default | How strictly the Companion checks the model's citations. strict: every paragraph must cite evidence. lenient: citations are optional, but any citation must point to supplied evidence. | Keep strict. Use lenient when a small model such as llama3 keeps failing and the chat says the model is unavailable. | (`strict`) |
| `COEM_PLM_SANDBOX` | Leave it | Practice PLM file for write-back. Never a real PLM. | Keep. | (`data/computer-oem-npi/plm-sandbox.json`) |
| `DATA_PRODUCT_STORAGE` | Leave it | Separate folder for data packages. | Empty uses products in ARTIFACT_STORAGE. Keep an existing value in an upgrade. | empty |
| `EIF_MAX_INGEST_BYTES` | Leave it | Largest import file (500 MB). | Raise it for larger files. | `524288000` |
| `AGENTIC_MAX_UPLOAD_BYTES` | Leave it | Largest file for an agent (25 MB). | Keep. | `26214400` |
| `ONTOLOGY_MAX_UPLOAD_BYTES` | Leave it | Largest ontology file (25 MB). | Keep. | `26214400` |
| `ONTOLOGY_AGENT_MAX_BYTES` | Leave it | Largest file the ontology agents read (25 MB). | Keep. | `26214400` |
| `ONTOLOGY_AGENT_ALLOWED_ROOTS` | Leave it | Folders the ontology agents may read, separated by semicolons. | Keep. | `data;ontology;backend/test_data;ontology_uploads` |
| `EIF_SERVICE_RUNTIME_MODE` | Leave it | One Python environment for all services, or one for each. | Keep shared. | `shared` |
| `EIF_POSTGRES_MODE` | Leave it | Whether EIF starts PostgreSQL itself. | Keep external: your administrator runs it. service and portable need the settings below. | `external` |
| `EIF_POSTGRES_SERVICE_NAME` | Leave it | Windows service name of PostgreSQL. | Only with EIF_POSTGRES_MODE=service. | empty |
| `EIF_POSTGRES_BIN_DIR` | Leave it | Program folder of PostgreSQL. | Only with EIF_POSTGRES_MODE=portable. | empty |
| `EIF_POSTGRES_DATA_DIR` | Leave it | Data folder of PostgreSQL. | Only with EIF_POSTGRES_MODE=portable. | empty |
| `EIF_POSTGRES_CONNECT_TIMEOUT_SECONDS` | Leave it | Wait for a database connection (1 to 60 seconds). | Raise it only for a slow network. | `10` |
| `EIF_POSTGRES_POOL_SIZE` | Leave it | Open database connections per service. | Keep. | `8` |
| `EIF_POSTGRES_GRAPH_POOL_SIZE` | Leave it | Database connections reserved for graph reading. | Keep. | `4` |
| `EIF_POSTGRES_LEASE_POOL_SIZE` | Leave it | Database connections reserved for job control. | Keep. | `4` |
| `EIF_METADATA_STORAGE` | Leave it | Where descriptive data is kept. | Keep. Changing it needs a migration. | `neo4j` |
| `EIF_CEIM_IDENTITY_MODE` | Leave it | How records get their identity. | Keep scoped. legacy is only for old data. | `scoped` |
| `OSLC_TRS_STORE` | Leave it | Where link changes are recorded. | Keep postgres. | `postgres` |
| `OSLC_CLIENT_TIMEOUT_SECONDS` | Leave it | Wait for another OSLC tool, in seconds. | Keep. | `20` |
| `EIF_PIPELINE_EXECUTION_MODE` | Leave it | Runs data jobs in the background. | Keep worker. Setup refuses other values. | `worker` |
| `EIF_PIPELINE_LEASE_SECONDS` | Leave it | How long a worker holds a job without a sign of life. | Keep. | `300` |
| `EIF_PIPELINE_POLL_SECONDS` | Leave it | How often a worker looks for jobs. | Keep. | `5` |
| `EIF_PIPELINE_WORKER_STALE_SECONDS` | Leave it | When a silent worker counts as stopped. | Keep. | `60` |
| `EIF_PIPELINE_JOB_TIMEOUT_SECONDS` | Leave it | Longest data job, waiting time included. | Raise it when large jobs time out. | `900` |
| `EIF_REQUEST_TIMEOUT_SECONDS` | Leave it | Longest page request, in seconds. | Keep. | `90` |
| `EIF_CONTROL_REQUEST_TIMEOUT_SECONDS` | Leave it | Longest status or sign-in request. | Keep. | `15` |
| `EIF_MAX_INFLIGHT_REQUESTS` | Leave it | Requests one service handles at the same time. | Keep. | `64` |
| `EIF_MAX_INFLIGHT_CONTROL_REQUESTS` | Leave it | The same for status and sign-in. | Keep. | `16` |
| `GRAPH_PUBLICATION_TIMEOUT_SECONDS` | Leave it | Longest publication to the graph, in seconds. | Raise it when a large model times out. | `180` |
| `GRAPH_PUBLICATION_WRITE_TIMEOUT_SECONDS` | Leave it | Separate limit for writing a large model. | Leave it out to use the value above. | (`600`) |
| `GRAPH_PUBLICATION_ACTIVATION_TIMEOUT_SECONDS` | Leave it | Separate limit for activating it. | Leave it out to use GRAPH_PUBLICATION_TIMEOUT_SECONDS. | (`300`) |
| `ONTOLOGY_PUBLICATION_WORKER_CONCURRENCY` | Leave it | Ontologies published at the same time (1 to 8). | Keep. | (`2`) |
| `ONTOLOGY_PUBLICATION_QUEUE_TIMEOUT_SECONDS` | Leave it | Longest wait before a publication starts. | Keep. | (`600`) |
| `ONTOLOGY_PUBLICATION_JOB_TIMEOUT_SECONDS` | Leave it | Longest publication in total. | Keep. | (`2430`) |
| `AGENTIC_EXECUTION_MODE` | Leave it | Runs agents in the background so that they survive a restart. | Keep worker. process only with AUTH_MODE=entra. | `worker` |
| `AGENTIC_WORKER_CONCURRENCY` | Leave it | Agents that run at the same time. | Keep. | `4` |
| `AGENTIC_TOOL_TIMEOUT_SECONDS` | Leave it | Longest single agent step. | Keep. | `330` |
| `AGENTIC_RUN_TIMEOUT_SECONDS` | Leave it | Longest agent run. | Keep. | `1800` |
| `LLM_REQUEST_TIMEOUT_SECONDS` | Leave it | Longest wait for a model answer. | Keep. | `300` |
| `OLLAMA_MAX_CONCURRENCY` | Leave it | Requests sent to Ollama at the same time. | Lower it for a small server. | `4` |
| `OLLAMA_FAILURE_THRESHOLD` | Leave it | Failures before EIF pauses requests to Ollama. | Keep. | `3` |
| `OLLAMA_CIRCUIT_COOLDOWN_SECONDS` | Leave it | Length of that pause. | Keep. | `30` |
| `COMPANION_RETRIEVAL_TIMEOUT_SECONDS` | Leave it | Longest search for evidence. | Keep. | `15` |
| `COMPANION_WINDCHILL_TIMEOUT_SECONDS` | Leave it | How long the Companion waits for Windchill before it uses the last known status. | Keep. | `20` |
| `AGENT_SESSION_IDLE_SECONDS` | Leave it | A Companion session ends after this time without use. | Keep. | `1800` |
| `AGENT_SESSION_MAX_SECONDS` | Leave it | Longest Companion session. | Keep. | `86400` |
| `AGENT_MEMORY_QUERY_TIMEOUT` | Leave it | Longest search in agent memory. | Keep. | `5` |
| `AGENT_PROMPT_VERSION` | Leave it | Label in the agent records. | Keep. | `1` |
| `AGENT_FAILURE_RATE_ALERT_THRESHOLD` | Leave it | Share of failed runs that raises an alert (0.2 is 20 percent). | Keep. | `0.2` |
| `AGENT_STUCK_RUN_SECONDS` | Leave it | When a run is reported as stuck. | Keep. | `900` |
| `AGENTIC_MCP_MAX_SESSIONS` | Leave it | Connections to agent tools at the same time. | Keep. | `4` |
| `AGENTIC_MCP_IDLE_SECONDS` | Leave it | When an unused tool connection closes. | Keep. | `60` |
| `ENGINEERING_WORKFLOW_TIMEOUT_SECONDS` | Leave it | Longest engineering import in total. | Raise it when a large import times out. | `1500` |
| `ENGINEERING_CONVERSION_TIMEOUT_SECONDS` | Leave it | Longest file conversion. | Raise it when a large file times out. | `180` |
| `ENGINEERING_CONVERSION_MAX_RESULT_BYTES` | Leave it | Largest conversion result (256 MB). | Raise it when an import reports this limit. Highest value 1073741824. | (`268435456`) |
| `MERGE_VALIDATION_TIMEOUT_SECONDS` | Leave it | Longest check of a merge. | Keep. | `180` |
| `GOVERNANCE_AUDIT_TIMEOUT_SECONDS` | Leave it | Longest ontology quality check (1 to 300). | Keep. | `60` |
| `DECISION_POLICY_TIMEOUT_SECONDS` | Leave it | Longest check of decision rules (1 to 120). | Keep. | `30` |
| `EIF_REASONER_TIMEOUT_SECONDS` | Leave it | Longest ontology consistency check. | Raise it for a large ontology. | `60` |
| `SYSML_V2_SNAPSHOT_TIMEOUT_SECONDS` | Leave it | Longest read of a SysML v2 repository. | Keep. | `300` |
| `ONTOLOGY_GOVERNANCE_PROFILE` | Leave it | Rule set for ontology quality checks. | Keep. | `imported_standard` |
| `ONTOLOGY_GOVERNANCE_POLICY_FILE` | Leave it | Your own rule file (JSON). | Empty uses the supplied rules. | empty |
| `QIF_TASK_STORAGE` | Leave it | Where QIF work is kept. | Keep local for one server. | `local` |
| `QIF_TASK_ROOT` | Leave it | Shared folder for QIF work. | Only with QIF_TASK_STORAGE=shared. | (`E:/EIF-shared/qif-workflows`) |
| `QIF_MAX_PENDING_TASKS` | Leave it | QIF files waiting at the same time. | Keep. | `16` |
| `QIF_TASK_TIMEOUT_SECONDS` | Leave it | Longest QIF task. | Keep. | (`900`) |
| `DATA_PRODUCT_OUTBOX_CONCURRENCY` | Leave it | Data packages delivered at the same time. | Keep. | `4` |
| `DATA_PRODUCT_OUTBOX_BATCH_TIMEOUT_SECONDS` | Leave it | Longest delivery round. | Keep. | `30` |
| `USE_UNSTRUCTURED_LLM` | Leave it | Uses a separate model that reads pictures in documents. | Keep false. | (`false`) |
| `UNSTRUCTURED_LLM_TYPE` | Leave it | Provider of that model. | openai or mistral. | (`openai`) |
| `UNSTRUCTURED_OPENAI_MODEL` | Leave it | OpenAI model that reads pictures. | Only with UNSTRUCTURED_LLM_TYPE=openai. | (`<vision-model-id>`) |
| `UNSTRUCTURED_MISTRAL_MODEL` | Leave it | Mistral model that reads pictures. | Only with UNSTRUCTURED_LLM_TYPE=mistral. | (`<vision-model-id>`) |

## Names not listed here

The code has further internal limits with safe defaults. They are not needed for an installation. `<KEY NAME>_ACTOR` and `<KEY NAME>_EXPIRES_AT` set the person and the end date of one key of section 7. `EIF_GATEWAY_<SERVICE>_PATH` changes one path behind a gateway ([API gateway setup](API_GATEWAY_SETUP.md)). Service addresses (`..._SERVICE_URL`) are derived from section 2 or 5; do not set them by hand. Browser settings are in `frontend/.env.local` and normally need no change.
