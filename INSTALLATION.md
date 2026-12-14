# Engineering Intelligence Fabric customer installation

## Start here: local or gateway?

**A normal local installation does not need an API gateway URL or subscription key.** Use `EIF_ROUTING_MODE=local` and leave `EIF_API_GATEWAY_URL` and `EIF_APIM_SUBSCRIPTION_KEY` empty.

For remote access through Azure API Management, complete the separate [API gateway setup](docs/installation/API_GATEWAY_SETUP.md): provision/reach APIM, register the ten services, configure a product/subscription and policies, then switch routing. The gateway base normally looks like `https://<apim-name>.azure-api.net`; it is not the frontend, developer portal or LLM URL. Obtain the subscription key from that APIM instance's active API/product subscription, not from Nexus.

**What to enter and why:** [step 1.4](#step-14-collect-the-values-setup-asks-for) lists the values to collect, [step 2.3](#step-23-check-your-settings) checks them, and the [settings reference](docs/installation/SETTINGS_REFERENCE.md) explains every setting. Installation/update scripts do not provision Azure gateway resources or issue subscription keys. The longer operator reference is supplementary; follow this runbook for the installation sequence.

Follow this runbook in order. Commands use `E:\App\PMem` as the example release root; replace that directory with your installation location. Use **deploy/Setup-EIF.cmd** for Windows installation, update, repair, Start, Stop and Restart. Linux, gateways, remote databases and optional components have separate procedures in the [operator reference](docs/installation/OPERATOR_REFERENCE.md).

## Quick path and checks

Install, update, repair, start and stop with **`deploy\Setup-EIF.cmd`**. The complete ordered procedure is sections 1 and 2 below; do not skip a step.

Two read-only checks are available with `deploy\diagnose-eif.ps1`, run from the release root:

| Command | Use |
| --- | --- |
| `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\diagnose-eif.ps1 -Phase Package` | Validate the release files offline, before installation day |
| `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\diagnose-eif.ps1 -Phase All -EnvFile .\.env.local` | Check configuration, dependencies and running services on an installed system |

Readiness does not establish that every business workflow passed; section 3 is the acceptance check.

## Optional historical Engineering ODS evaluation data

For an Ollama-based customer sandbox, follow the [provider configuration and demo acceptance sequence](docs/installation/CONFIGURATION.md#customer-sandbox-ollama-and-engineering-ods-acceptance). Model discovery, inference capability, governed publication and analytics publication are separate gates. The independent [Engineering ODS toolkit](deploy/standalone/engineering_ods/README.md) generates historical case/options, current evaluation records and their contextual links. Run it outside application startup; it uses existing ontology and central CR/CO APIs. Setup and upgrade do not seed historical decisions, fabricate agent memory or publish evaluation data automatically. The package includes no previous environment registration state or credentials. Use the customer's configured ontology and OSLC endpoints and authorized stage identities.

Upgrade preflight reviews `deploy/infra/deployment/retired-files.json`. Only exact retired vendor hashes are eligible for cleanup after tracked services stop; customized/unknown versions are preserved for operator review. Configuration, credentials, databases, uploads and active regression tests are not cleanup targets. Git source retains regression suites; the customer runtime ZIP excludes backend/frontend development test files.

## 1. Prepare the machine

Complete these steps in order. Each step ends with an expected result. If a step fails, fix it before continuing; the installer will stop at the first missing piece.

Detailed prerequisite installers, Maven, TLS settings and the pgAdmin alternative are in [Prerequisites and database setup](docs/installation/DATABASE_AND_PREREQUISITES.md).

### Step 1.1 Get the release

Install only from the customer release ZIP, named `EIF-customer-release-<commit>.zip` (`<commit>` is the short git commit it
was built from, for example `EIF-customer-release-3ba4fc7.zip`). The ZIP is **not** in the GitHub repository: it is a build
output (about 24 MB, including a generated OWL-DL worker) and git does not store it.

**Where to get it**

- **You received the ZIP** (from the EIF team, a file share or a GitHub Release): use that file and go to the table below.
- **You have only the repository** (a git checkout of branch `EIF`): build the ZIP yourself, on a machine with the
  repository's Python environment, Maven and a JDK 17 or later:

  ```powershell
  Set-Location -LiteralPath 'D:\Path\To\PMem'                  # the git checkout
  git status --short                                         # must print nothing: the packager refuses a dirty tree
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\reasoner\build.ps1   # builds the OWL-DL worker JAR
  $commit = git rev-parse --short HEAD
  .\backend\.dt_venv\Scripts\python.exe .\deploy\tools\build_customer_release.py --output ".\release-dist\EIF-customer-release-$commit.zip"
  ```

  Expected: `PASS: <n> tracked release files; runtime data and development evidence excluded.` The ZIP is in the
  checkout's `release-dist\` folder; the EIF team also keeps each delivered release, with a `.sha256` file, in
  `deliverables\customer-release\` (on the build machine; like `release-dist\`, not pushed to GitHub). Copy it to the target machine. Each built release and its SHA-256 is recorded in
  `docs/audits/` (for example `docs/audits/customer-release-3ba4fc7-2026-12-11.md`); compare with
  `Get-FileHash <zip> -Algorithm SHA256`.

The **release folder** (release root) in this runbook is the folder you extract the ZIP into, for example `E:\App\PMem`. It
contains `Install-EIF.cmd` and `deploy\Setup-EIF.cmd`.

**Installing from GitHub instead of a ZIP.** A `git clone -b EIF` or GitHub's **Code → Download ZIP** (the default branch is `EIF`) has the same code but not the generated OWL-DL worker. Build it once in that folder with `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\reasoner\build.ps1` (Maven and JDK 17 or later), then use that folder as the release folder. Without it, Setup stops with `Missing OWL-DL worker`. A GitHub copy also has the Windchill demo load files in `deliverables\windchill-bearing-demo\`, which the release ZIP leaves out.

| Action | Command | Expected |
| --- | --- | --- |
| Confirm the ZIP is on this machine | `Get-Item E:\App\EIF-customer-release-*.zip` | One file, about 24 MB (about 40 MB extracted) |
| Extract it into a new folder | `Expand-Archive -Path <zip path> -DestinationPath E:\App\PMem -Force` | No error |
| Confirm the release root | `Test-Path E:\App\PMem\deploy\Setup-EIF.cmd` | `True` (if `False`, the ZIP was extracted one folder too deep) |
| Confirm the OWL-DL worker | `Test-Path E:\App\PMem\backend\ontology_service\resources\reasoner\depo-owl-dl.jar` | `True` |
| Verify package integrity (from the release root) | `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\deployment\test-installation-package.ps1` | `{"status":"ok", ...}` |

Upgrading an existing installation: copy the existing root `.env.local` into the release root before Setup. A new folder otherwise starts with a new configuration. Backups are in section 5.

### Step 1.2 Install the prerequisites

Install these in order, as an administrator. Open a **new** PowerShell window after each installer.

| # | Component | Check | Expected |
| --- | --- | --- | --- |
| 1 | Python 3.12, 64-bit (with the `py` launcher) | `py -3.12 --version` | `Python 3.12.x` |
| 2 | Node.js 24 or later | `node --version`; `npm.cmd --version` | `v24.x` or newer; npm 10.2 or newer |
| 3 | Java 17 or later (for ontology consistency checks) | `java -version` | Version 17 or newer |
| 4 | PostgreSQL client `psql` | `psql --version` | A version line |

Maven and Git are needed only to build a release from GitHub source. The customer ZIP already contains the built JAR. Full installer names, the Maven steps and the source-build commands are in [Prerequisites and database setup](docs/installation/DATABASE_AND_PREREQUISITES.md).

### Step 1.3 Create the database, role and schema (database administrator)

The complete PostgreSQL sequence, with every script and its expected result, is in [PostgreSQL: ordered steps and scripts](docs/installation/POSTGRESQL.md) (steps P1 to P5). The steps below are the minimum for a new installation.

Setup does not create databases, roles or schemas. It only applies migrations to an existing schema. The schema name in this step **must equal** `EIF_DATABASE_SCHEMA` in `.env.local` (default `eif`). A mismatch stops the install at **PostgreSQL schema migration** with `Configured PostgreSQL schema '<name>' does not exist`.

1. Choose the names. The commands below use the defaults: database `eif`, role `eif_app`, schema `eif`. Use the same schema name in `.env.local` in step 2.2.
2. As the PostgreSQL administrator, from the release root:

   ```powershell
   psql -h <db-host> -p 5432 -U postgres -v eif_role=eif_app -v eif_database=eif -v eif_schema=eif -f .\deploy\infra\postgres\create-eif-database.sql
   ```

   Expected: the script prompts for the new role's password and ends without errors. An existing role or database is reused. An existing schema stops the script unless the same schema name is also passed as `confirm_drop_schema`, which deletes its data (see [P1](docs/installation/POSTGRESQL.md#p1-create-the-role-database-and-schema-first-installation-only)).
3. Allow the EIF server to connect. On the database server, find the configuration file with `SHOW hba_file;`, then add this line above any `reject` rule:

   ```text
   host  eif  eif_app  <EIF server IP>/32  scram-sha-256
   ```

   Run `SELECT pg_reload_conf();`. Expected: `t`. If the EIF server can't connect without SSL, use `host` and see the TLS notes in the [prerequisites file](docs/installation/DATABASE_AND_PREREQUISITES.md#network-without-ssltls).
4. Test from the EIF server:

   ```powershell
   psql "host=<db-host> port=5432 dbname=eif user=eif_app sslmode=require" -c "select 1;"
   ```

   Expected: a row containing `1`. On a network without SSL, use `sslmode=disable gssencmode=disable`.

If a DBA prefers pgAdmin 4, the same result is described in the [prerequisites file](docs/installation/DATABASE_AND_PREREQUISITES.md#alternative-create-the-database-with-pgadmin-4). Use the same names.

### Step 1.4 Collect the values Setup asks for

Fill in this table before you start. Setup asks for these values and nothing else; it creates all keys itself.

| Setup question | Why EIF needs it | Who has the value | Usual value | Your value |
| --- | --- | --- | --- | --- |
| PostgreSQL host and port | EIF keeps its records and approvals there | Database administrator | `127.0.0.1` and `5432` on the same computer | |
| Database, schema, user | The names created in step 1.3 | Database administrator | `eif`, `eif`, `eif_app` | |
| Database password | Login of that user, not of `postgres` | Database administrator | none | keep it in your password store |
| Neo4j address | EIF keeps the knowledge graph there | Neo4j administrator | `bolt://127.0.0.1:7687`; with encryption `bolt+s://server:7687` | |
| Neo4j database and user | Where EIF may read and write | Neo4j administrator | `neo4j` and `neo4j` | |
| Neo4j password | Login of that user | Neo4j administrator | none | keep it in your password store |
| SSL/TLS supported? (remote servers only) | Encrypts passwords and data on the network | Database administrators | `y` | |
| Language model (optional) | AI answers and recommendations | Whoever runs your model or cloud account | `0` (add it later), or Ollama with its address and model names | |

Windchill, an API gateway and other options are **not** part of the first installation. Add them when EIF runs (step 2.6).

### Step 1.5 Open the release folder and check the tools

```powershell
Set-Location -LiteralPath 'E:\App\PMem'
Test-Path -LiteralPath '.\deploy\Setup-EIF.cmd'
py -3.12 --version
node --version
npm.cmd --version
```

Expected: `True`, Python 3.12.x, Node v24.x or newer, npm 10.2 or newer. Portable tools can use explicit paths; Setup accepts `-Python 'C:\Path\To\Python312\python.exe'`.

## 2. Install

### Step 2.1 Choose the scenario

- **New installation:** complete section 1 first. Have the database connection (host, port, database, role, password) and the Neo4j connection (URI, database, user, password) ready. Setup prompts for them and generates application keys.
- **Existing deployment:** back up and keep the root `.env.local`, `frontend\.env.local`, databases and durable artifacts (section 5). Keeping the original root file retains deployed application keys.

### Step 2.2 Run Setup

Run **one** of these. Do not run two installers at once.

- **One-click (new installation or reinstall):** double-click `Install-EIF.cmd` in the release folder. It runs the read-only diagnostics (and offers fixes), stops any EIF services still running from an earlier installation, runs Setup, restarts all EIF services and the frontend from this release, and verifies them. It ends with a report; if it stops, correct the reported problem and double-click it again (completed stages are reused). A separate Start is not needed.
- **Menu (recommended):** open the release folder, double-click `deploy\Setup-EIF.cmd`, choose **1 — Install / update / repair**.
- **PowerShell:**

  ```powershell
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\windows\setup-eif.ps1 -Action Setup
  ```

On first use, Setup asks the questions of [step 1.4](#step-14-collect-the-values-setup-asks-for) and says for each what it is for. Press Enter to accept a value in brackets. Answer `n` to the SSL/TLS question only on a trusted private network, then type `YES`.

Password entry is hidden. Setup then validates the release, configuration, prerequisites and artifact storage **before** it stops any running application process.

### Step 2.3 Check your settings

Setup writes your answers to `.env.local` in the release folder. Every setting in that file has a comment that says what it does and what to enter.

1. Double-click **`Check-EIF-Settings.cmd`** (or choose **5** in `deploy\Setup-EIF.cmd`). It changes nothing and shows no passwords.
2. Read the result:

   | Result | Meaning | What to do |
   | --- | --- | --- |
   | `the settings are complete` | Nothing to correct | Continue with step 2.4 |
   | `MUST FIX <setting>` | EIF cannot be installed like this | Enter the value described below the message |
   | `FEATURE <setting>` | An optional feature is on but incomplete | Complete it, or turn the feature off |

3. To correct a value, open `.env.local` in Notepad, change the text after `=`, save, and run the check again.
4. For more about a setting, look it up in the **[settings reference](docs/installation/SETTINGS_REFERENCE.md)**. You normally need only its sections 1 to 3.

Rules for the two files:

- Keep `.env.local` private and back it up: it holds passwords and the keys Setup created. An upgrade needs the same file.
- `frontend\.env.local` is public and normally needs no change. Never put a password or key in it.
- First-run connection values are validated before staged configuration is promoted. An existing `.env.local` is never replaced. After an upgrade, `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\configure-eif.ps1 -CheckExisting` lists settings that are new in the release; `-UpdateMissing` adds them with their defaults.
- Set `SMRL_SOURCE_DIR` to your licensed ISO SMRL folder so Setup loads only the AP242 ed. 5 and AP239 schema files the application needs. QIF 3.0 is bundled. List the files first with `python deploy/infra/deployment/load-standard-schemas.py --list`; see [industry-standard schemas](docs/installation/OPERATOR_REFERENCE.md#industry-standard-schemas-ap242-ap239-qif).
- Guided setup defaults to `-CredentialPolicy Synchronize`. Repeating setup with the same file does not rotate matching keys. To reject replacements instead, add `-CredentialPolicy Validate`.

Public access through APIM or a reverse proxy is configured after the first successful install: follow the [ordered gateway configuration](docs/installation/OPERATOR_REFERENCE.md#public-access-through-apim-or-a-reverse-proxy). Local installs need no gateway URL or subscription key.

### Step 2.4 Follow the installer stages

| Order | Installer action | Expected result |
| --- | --- | --- |
| 1 | Check release, configuration, Python/Node versions and writable artifact storage. Existing deployments receive read-only database upgrade checks. | Preflight passes before shutdown. |
| 2 | Stop tracked frontend and backend processes using ownership checks. | PostgreSQL and Neo4j servers keep running. |
| 3 | Install or reuse verified Python and npm dependencies; build the frontend. | `frontend\dist\index.html` exists. |
| 4 | Check PostgreSQL connectivity and deployment mode. | Database reachable; new or existing mode reported. |
| 5 | Apply PostgreSQL schema migrations. | Migrations pass. The database is not recreated. |
| 6 | Apply the application credential policy. | Validation or synchronization passes. |
| 7 | Provision and validate the Neo4j schema; start APIs and workers. | Backend readiness passes. |
| 8 | Start and verify the frontend; stage ontology upgrade review if needed. | Frontend URL and success message printed. |

If stage 5 fails with `Configured PostgreSQL schema ... does not exist`, return to step 1.3 and make the schema name match `EIF_DATABASE_SCHEMA`. Then rerun the same command; completed stages are reused.

### Step 2.5 Confirm success

Expected messages: `EIF Windows installation completed successfully` and `Setup finished`. Open the frontend URL the installer reports (default `http://127.0.0.1:3000/`; the port is `EIF_FRONTEND_PORT` in root `.env.local`). Then continue with section 3 before treating the installation as accepted.

### Step 2.6 Turn on optional features

Do this only after step 2.5 succeeds, one feature at a time. Edit `.env.local`, run `Check-EIF-Settings.cmd`, then choose **Restart** in `deploy\Setup-EIF.cmd`.

| Feature | Instructions |
| --- | --- |
| Language model, if you answered `0` | [Settings reference, section 3](docs/installation/SETTINGS_REFERENCE.md#3-language-model); Ollama in detail: [CONFIGURATION.md](docs/installation/CONFIGURATION.md#customer-sandbox-ollama-and-engineering-ods-acceptance) |
| Windchill | [CONFIGURATION.md, "Windchill: turn it on"](docs/installation/CONFIGURATION.md#windchill-turn-it-on) |
| Access from other computers, API gateway | [API_GATEWAY_SETUP.md](docs/installation/API_GATEWAY_SETUP.md) and [settings reference, sections 2 and 5](docs/installation/SETTINGS_REFERENCE.md#2-where-people-open-eif) |
| AP242 and AP239 schemas, memory, OCR, other tools | [Settings reference, section 6](docs/installation/SETTINGS_REFERENCE.md#6-optional-other-features) |

## 3. Verify the application

- Open the reported frontend URL and confirm services are available.
- Select an ontology and inspect its classes and namespaces.
- Import a test schema and its dependencies, review the draft, and verify its publication job and Neo4j graph after approval.
- Test an instance import, review its ontology links, and complete its approved graph load.
- Test a SysML v1 model: **Import → Import instance graph**, source format **SysML model**, then your `.xmi` file. Approve it in Change Control and compare the loaded record and link counts with the request ([MBSE import](docs/MBSE_IMPORT.md)).
- Open **Data Products → KPIs and trends**. It is empty until reporting data has been prepared once (section 3.2).
- Send a small request to the configured LLM. HTTP 429 or unavailable local models means AI verification is incomplete even if installation succeeded.

For AI-assisted investigations, keep `AGENTIC_MODEL_CONTEXT_TOKENS=32768` in the root `.env.local` with Ollama and set `OLLAMA_NUM_CTX` to the context window of your model (llama3: `8192`), then restart. EIF shortens the evidence to fit the window. A lower `AGENTIC_MODEL_CONTEXT_TOKENS` refuses ordinary questions. A `needs input` result names the missing fields and changes nothing. Model summaries are advice, not verification. Shared service credentials count as one person; use individual identities for personal history.

### 3.1 Decision intelligence: change impact and engineering investigations

These features are part of the OEM NPI module and run in the agentic service. They are on by default.

**Settings** (root `.env.local`; all settings: [settings reference](docs/installation/SETTINGS_REFERENCE.md)):

| Setting | Default | Purpose |
| --- | --- | --- |
| `CI_ENABLED` | `true` | `false` hides Change Impact and its API in this environment. |
| `CI_LLM_PROVIDER` | follows `USE_LLM` | Language model for the AI recommendation agent (Anthropic, OpenAI, Mistral, AOI or Ollama). Unset or unreachable: the engine's choice is used. |
| `CI_WORKFLOW_MAX_RETRIES`, `CI_WORKFLOW_MAX_REVISIONS` | `3`, `2` | Bounds for agent retries and conflict revisions. |
| `CI_MAX_OPTIMALITY_GAP` | `0.02` | Largest solver gap a plan may be submitted with. |
| `CI_PROFILE_STORE` | `data/change-impact/profiles.json` | Approved mapping profiles for engineering investigations. Back it up with other durable data. |
| `COEM_PLM_SANDBOX` | `data/computer-oem-npi/plm-sandbox.json` | Sandbox PLM used for write-back. No real PLM is written in this release. |
| `COEM_VIEWER_URL` | `http://127.0.0.1:8190` | Rule viewer used by the plain-language rule engine. |

**Rule viewer.** Start it separately from the release root; it is not started by Setup:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\backend\plugins\computer_oem_npi\scripts\manage-module.ps1 -Action Start
```

Use `-Action Status` to check it and `-Action Stop` to stop it.

**Personal approval keys.** Agents never approve. Create individual keys for the people who decide:

- `decision_reviewer`: change board members who approve plans and write-back.
- `evidence_reviewer`: data stewards who approve investigation mapping profiles.

The person who proposes a mapping profile cannot approve it.

**Acceptance checks:**

1. **Decision intelligence › Change Impact › NPI change orders:** choose a change order and site, then **Analyze impact**. Expected: a decision summary, impact tiles and the AI agent's cited reasons (or "Not used" with the reason when no model is reachable).
2. **Supplier risk events:** open a notice. Expected: an exposure summary, site exposure and supplier risk dimensions.
3. **Recommendations › Engineering investigation:** choose an investigation, then **Analyze investigation**. Expected: a recommended option, an option chart and requirement checks.
4. **Recommendations › Similar Parts** and **Process Context:** search a part, select the record, then **Analyse**. Expected: a summary, a chart and result tables.
5. Optional: with a `decision_reviewer` key, submit and approve a plan; the sandbox write-back must report the change as released and reconciled.

An empty investigation list means no investigation data is loaded or no mapping matches your vocabulary. Use **Mapping profile** on that screen to propose a mapping for steward approval.

An **ontology upgrade review** notice means corrected drafts require review. It is not an installation error. Review `logs/installation/ontology-upgrade-v2/plan.json` through Ontology Junction lifecycle controls. Existing publications remain until reviewed replacements are published. Setup does not automatically approve mappings, replace active publications or relink existing instances.

In Admin → Maintenance, **Clear Import Workflows** removes quiescent instance-import and schema-set task history, task-owned files and PostgreSQL artifact manifests. Clear Graph and Import Workflows includes this operation. Running tasks and uncertain publication outcomes block cleanup. Graph Reset alone retains Import history. Published ontology artifacts, data products and separate agent audit history are retained. Small deletion receipts prevent stale workers from restoring cleared workflows. For disposable clean-reinstall tests, see [clean reinstall acceptance](docs/installation/OPERATOR_REFERENCE.md#clean-reinstall-acceptance-for-disposable-test-environments).

### 3.2 Import workflows and KPI reporting

Install, update and repair approve these bundled workflows through Change Control. Where the approval policy requires a separate reviewer, they wait there and the installer prints a warning; approve them in **Change Control → Workflow maintenance changes**.

| Workflow | Needed for |
| --- | --- |
| `semantic-source-validation:1.2.0` | Import of AP242, PLMXML, QIF, ReqIF, Windchill and SysML v1 sources |
| `graph-source-snapshot:1.0.0`, `rdf-semantic-materialize:1.0.0`, `semantic-business-mart:1.0.0` | Reporting tables behind **KPIs and trends** and the KPI Decision Assistant |

Approving a workflow loads no data. Each model import and each reporting model still needs its own approval. Reporting data is a snapshot: prepare it again to refresh the figures. The steps are in [Data product ingestion](docs/DATA_PRODUCT_INGESTION.md#prepare-the-kpi-reports).

Optional: set `OLLAMA_KEEP_ALIVE=30m` in root `.env.local` and restart, so the first KPI answer after a pause does not wait for the language model to load.

## 4. Start, stop and restart

Open **deploy/Setup-EIF.cmd** and choose **Start**, **Stop** or **Restart**. Application lifecycle commands leave PostgreSQL and Neo4j servers running. Rerun Install/update/repair after changing source files or dependencies.

For command-line use, run the required action individually from the release root:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\windows\setup-eif.ps1 -Action Start
```

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\windows\setup-eif.ps1 -Action Stop
```

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\windows\setup-eif.ps1 -Action Restart
```

**Start by itself after a restart:** run `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\windows\eif-autostart.ps1 -Action Enable` once as the Windows user who runs EIF (`Disable` removes it, `Status` shows it). EIF then starts when that user signs in and waits until Neo4j answers; a database in Neo4j Desktop must still be started there. Progress is in `logs/windows-services/autostart.log`.

### 4.1 Windchill change auto-pull

When `WINDCHILL_MCP_ENABLED=true`, **Start** and **Restart** also start the Windchill change auto-pull, and **Stop** ends it. This is how Windchill changes reach EIF; nobody types change numbers.

Before the first start:

1. Set the Windchill values in `.env.local`. A new `.env.local` has them off, so copy the ready block in [CONFIGURATION.md, "Windchill: turn it on"](docs/installation/CONFIGURATION.md#windchill-turn-it-on): `WINDCHILL_MCP_ENABLED=true`, `WINDCHILL_MCP_URL`, the authentication (`WINDCHILL_MCP_AUTH`), `EIF_PLM_SOURCE_ID`, and `WINDCHILL_ORCHESTRATOR_ENABLED=true` so agents start on Windchill states. Start and Restart name any missing setting. Optional: `WINDCHILL_MCP_DISCOVER_SINCE` (how far back the first run looks; default 7 days) and `WINDCHILL_MCP_POLL_SECONDS` (default 120).
2. Register the PLM source once (`python -m backend.windchill_mcp.setup_source`, see [docs/WINDCHILL_MCP_INTEGRATION.md](docs/WINDCHILL_MCP_INTEGRATION.md) section 5.3).
3. Run Install/update/repair once, so the workflow `semantic-source-validation:1.1.0` (the first that accepts Windchill) is approved. Auto-pull keeps using 1.1.0; file imports use the newest approved version.

What happens next, every cycle:

| Step | Who | Where you see it |
| --- | --- | --- |
| Changed Windchill change requests are found and recorded | auto-pull (reads Windchill only) | `logs\windows-services\windchill-poller.err.log` |
| With `WINDCHILL_BOM_ENABLED=true`, the affected parts and their BOM (where used and parts used) are added to the change | auto-pull (reads Windchill only) | the graph, after approval |
| Each change is validated and an EIF change request is opened | auto-pull | **Change Control** |
| The change request is approved | the change owner | **Change Control** |
| The agent decision starts | auto-pull, after approval | **Quality Management** and the decision page |
| The outcome is written to the outbox (`<change>-<iteration>.json`, `.json.sha256`, `.pdf`) | auto-pull, when the decision completes | `WINDCHILL_OUTBOX_DIR` |
| The JSON and PDF are attached to the same Windchill change | Windchill attach job (customer), or auto-pull with `wc_attach_file` when `WINDCHILL_ATTACH_ENABLED=true` | the change in Windchill |

To look up any Windchill part or BOM without waiting for a change, use **Admin > Agents & workflows > Ask an agent** with the Windchill Parts and BOM agent, for example `Show the BOM for <part number>`. It reads Windchill live and stores nothing.

Set `WINDCHILL_OUTBOX_DIR` to the folder the Windchill attach job reads (for example a file share). With `WINDCHILL_ATTACH_ENABLED=false` (default) EIF never writes to Windchill: it only drops files there. With `true` EIF attaches the two files itself through `wc_attach_file` (set `WINDCHILL_MCP_APIM_HEADER=api-key` for the customer APIM). Each file is written under a temporary name and renamed when complete, so the job never picks up a partial file. Without the setting, no outcome files are written.

For a change to get a recommendation, not only "needs evidence", Windchill must carry the EIF case id (`EIF_SOURCE_ID`, for example `CHG-INV-031`), and quality must record the escape point on a CAPA that shares an affected part with the change, as a line starting with `Escape point:` in **Description** or **Request additional information**. The CAPA Investigation tab is not published by the Windchill API, so EIF cannot read it there.

Progress is kept in `data\windchill\poller-state.json`. To check it, read the log: each cycle prints `Discovered n change(s)` and `Change stages`. A change with no affected objects in Windchill is skipped and logged; edit it in Windchill and it is picked up. If the start step warns that auto-pull did not start, the rest of EIF is running; read the log, fix the setting it names, and choose **Restart**.

### 4.2 Load the demo

After EIF is installed and running, double-click `Load-EIF-Demo.cmd` in the release folder. It is safe to run again; each run skips what is already done and ends with a **Still to do** list.

| It does (operator steps only) | You or the owners still do |
| --- | --- |
| Checks EIF is running and names any missing Windchill setting | Set them (CONFIGURATION.md, "Windchill: turn it on") and Restart |
| Generates and registers the two Engineering ODS demo investigations (INV-2026-031 with its 2024 historical 8D case and decisions, and the follow-up INV-2026-044), and requests review | Owners approve, release and publish each one ([CUSTOMER_RUNBOOK.md](deploy/standalone/engineering_ods/CUSTOMER_RUNBOOK.md) section 4); run `Load-EIF-Demo.cmd` again to confirm "Published and verified" |
| Checks that the SysML import and KPI reporting workflows are approved, and whether KPI reports exist | Approve a missing workflow; load your SysML model; prepare the KPI reports ([DEMO-USER-GUIDE.md](docs/DEMO-USER-GUIDE.md)) |
| Registers and approves the Windchill PLM source (`setup_source`) | Windchill team loads `deliverables\windchill-bearing-demo\` (GitHub copy), sets `EIF_SOURCE_ID=CHG-INV-031` on the demo change and moves the CR to AI_PENDING |

Recommendations from history appear only after the ODS investigations are published and the Windchill change carries `EIF_SOURCE_ID`; before that, change impact shows "needs evidence". Runtime state is kept in `data\demo\engineering-ods\`. The demo data is authored, not customer or engineering-approved data.

### 4.3 Check the agents

Run this after installation, after a configuration change, or when agents seem to do nothing. It checks every step from the settings to the agents' results and prints one line per step: **PASS**, **WARN** or **FAIL**, with the reason. It is read only.

- **Admin page:** **Admin → Agents & workflows → Check agents.**
- **Command:** double-click `Check-EIF-Agents.cmd` in the release folder. Add `--run-agents` (`Check-EIF-Agents.cmd --run-agents`) to also run each agent once on a record that is in its trigger state now. That stores results in EIF only and never writes to Windchill.

| Step | FAIL or WARN means | What to do |
| --- | --- | --- |
| settings | Windchill setting or credential missing | CONFIGURATION.md, "Windchill: turn it on"; Restart |
| windchill | The Windchill MCP did not answer; the line gives its HTTP status and reason | Pass the reason (and `activityId`, if shown) to the Windchill or gateway team |
| states:<agent> | No record is in that trigger state now; the states actually seen are listed | If the workflow names the state differently, set `WINDCHILL_STATES_<AGENT>` ([settings reference, section 4](docs/installation/SETTINGS_REFERENCE.md#4-optional-windchill)); Restart |
| poller | The poller has not run, or polls are failing (since when, last success, error) | Restart EIF; if Windchill is down, the poller retries by itself |
| process:<agent> | An agent gave up after `WINDCHILL_AGENT_MAX_ATTEMPTS` tries on a record (reason shown) | Fix the cause, then edit the record in Windchill so it runs again |
| eif | An EIF service did not answer | Restart EIF |
| llm | The language model is not ready, its endpoint is not https, or `OLLAMA_PROPOSAL_MODE=native` with a model that has no tool calling | Check the model settings; set `OLLAMA_PROPOSAL_MODE=structured` unless the model supports tools; ask the gateway owner for https |
| lessons | The lesson store could not be read | Check the database connection |

The poller's own log is `logs\windows-services\windchill-poller.err.log`; earlier runs are kept under `logs\windows-services\archive\`.

## 5. Update or repair

1. Back up PostgreSQL, Neo4j, durable artifacts and configuration. Confirm the restore procedure for the current schema version.
2. Place the complete matching release in the application directory, preserving root `.env.local`, `frontend\.env.local`, customer uploads and durable data. Use a maintenance window when replacing a running release. Review intentional credential changes before setup; guided synchronization applies them to PostgreSQL.
3. Run **deploy/Setup-EIF.cmd → Install / update / repair**. Do not manually stop services before its preflight.
4. Verify services and the browser workflow again. Review ontology upgrades and `logs/installation/ceim-upgrade-review/plan.json` separately. For `deploy/update-eif.ps1` commands, index updates and PMI regeneration, follow the [existing-customer procedure](docs/installation/OPERATOR_REFERENCE.md#existing-customer-update-indexes-and-pmi-rules).

Dependency receipts in `logs/installation/checkpoints` let setup reuse verified installations and retry failed stages. Configuration checks, imports, migrations and readiness still run; frontend source is rebuilt. Do not delete configuration or databases to retry installation.

For an existing customer deployment, run these commands **in sequence** from `E:\App\PMem` after placing the complete matching release:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\update-eif.ps1 -EnvFile .\.env.local -PreflightOnly
```

Continue only after preflight passes:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\update-eif.ps1 -EnvFile .\.env.local
```

The updater reconciles Python and frontend dependency locks automatically. Its checkpoints reuse verified unchanged dependencies; `-InstallDependencies` remains accepted for older commands. Do not use `-SkipFrontend` for this release's import, workflow-access or graph-display fixes. It validates settings and tracked process ownership before shutdown, applies pending migrations/indexes, rebuilds the UI and restarts services. Credentials, artifacts, histories and publication decisions are retained; failed imports and pending mappings are not replayed or approved.

Ontology inspection now uses `backend/Services/ontology_semantic_runtime.py`; the former optional Owlready runtime is removed. Semantica 0.6.7 is already pinned in `backend/requirements.txt`, `backend/requirements-lock.txt` and the ontology, graph and schema-sets service profiles. Do not install Owlready to resolve an ontology error. If those service environments predate the pinned profiles, run `deploy/update-eif.ps1 -EnvFile .\.env.local -InstallDependencies`. Lightweight conversion services can inspect asserted RDF with RDFLib; their result explicitly reports when Semantica validation has not run. Structural validation does not prove logical consistency. Existing SHACL, OWL-RL, lifecycle and publication checks remain separate.

OSLC read endpoints negotiate `application/json`, `text/turtle`, `application/rdf+xml` and `application/ld+json` using the `Accept` header. For example, request a built-in requirements shape with `Accept: application/ld+json` at `/oslc/shapes/requirements` under the configured OSLC service base URL. JSON-LD responses can be arrays or objects. Ontology JSON-LD input must use inline contexts: remote `@context` URLs and `@import` are rejected before parsing, including during legacy namespace detection and OSLC shape projection. Bundle the context definitions locally when preparing an offline customer deployment. This policy is separate from bounded remote XSD dependency resolution.

After success, press Ctrl+F5, choose **Revalidate access**, then check Import, Ontology Junction's Semantic Bridge, all four Graph Explorer views, Knowledge Companion and Recommendations. Confirm pending publication is distinguished from completed validation. Review a retained workflow before retrying an uncertain write. Customer acceptance requires these checks against the customer's URLs, credentials and data; an offline regression pass does not replace them.

### Customer browser errors and release acceptance

Use the [browser error and frontend-rebuild procedure](docs/installation/OPERATOR_REFERENCE.md#customer-browser-errors-after-an-update) and the [page reliability and authorization acceptance checks](docs/installation/OPERATOR_REFERENCE.md#deploying-the-page-reliability-and-authorization-fixes). Deploy the complete matching backend and frontend; do not disable authentication or clear workflow history to repair access.

For dependency corruption requiring a forced reinstall:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\windows\setup-eif.ps1 -ForceReinstall -Action Setup
```

This preserves configuration and data. Review migration history and backups after a schema migration failure. Do not restart an older release against a newer schema without a reviewed rollback procedure.

## 6. Resolve errors

### Browser registry, listener, CORS and reconnect failures

`No usable service response` means the browser could not expose an HTTP response. It does not prove an invalid API key. Browser JavaScript cannot distinguish a refused connection, a firewall/proxy failure and a CORS-blocked response from that error alone. A visible HTTP 401/403 is a different, authentication-related result. An HTTP 503 indicates a reachable service reporting unavailability.

Use this sequence on the deployed server; substitute the actual release directory for `E:\App\PMem`:

1. Open PowerShell and run `Set-Location 'E:\App\PMem'`. Keep the existing root `.env.local`; do not regenerate credentials to repair a network error.
2. Run `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\diagnose-eif.ps1 -EnvFile .\.env.local`. Inspect the first failed stage and its reported log path. Confirm the application listener address matches `EIF_SERVICE_HOST`. Backend peer URLs and browser-facing gateway URLs have different reachability requirements.
3. Inspect listeners with `Get-NetTCPConnection -State Listen | Where-Object { $_.LocalPort -in 8011,8014 } | Select-Object LocalAddress,LocalPort,OwningProcess`. A listener on `127.0.0.1` cannot receive connections addressed to the server's private network IP. Do not kill an unverified process or remove PID tracking files.
4. Set `ALLOWED_ORIGINS` to every exact browser origin in root `.env.local`, for example `http://127.0.0.1:3000,http://localhost:3000,https://portal.example.com`. Scheme, host and port must match; no paths, trailing slash or `*`. CORS does not open Windows Firewall ports and does not authorize API operations.
5. After changing backend configuration, run `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\manage-eif.ps1 -Action Restart -EnvFile .\.env.local`. This uses managed process identity checks; database servers remain running. For browser URL/build changes use the documented installer/update procedure so the frontend routing is regenerated.
6. Run `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\deployment\test-eif-deployment.ps1 -EnvFile .\.env.local`. The current diagnostic validates service readiness and authenticated CORS preflight for **every** configured origin, including `Authorization`, `Content-Type`, `X-API-Key` and `X-Request-ID`. Preflight itself sends no credentials and executes no write.
7. Run `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\windows\test-eif-browser-session.ps1 -EnvFile .\.env.local`. For the configured gateway add `-Gateway`. It creates and disconnects a temporary read-only session; it does not approve or publish data. Local success does not establish that a customer browser can reach the gateway.
8. From the actual customer browser, inspect DevTools → Network. Confirm the ingestion registry request `/api/v1/ontology/registered` routes to ingestion and `/api/v1/ontologies` routes to ontology. Confirm OPTIONS succeeds, the returned `Access-Control-Allow-Origin` matches the page origin, and the response request ID is visible. For a public frontend use externally reachable HTTPS gateway URLs; private `10.x.x.x` addresses and HTTP services behind an HTTPS page will fail for external users.

The local session broker is available only with loopback frontend binding and local routing. It grants only configured scopes, uses a bounded 12-second authority read timeout, and does not expose its administrator key. Public/gateway deployments use their configured authentication flow. Revalidate access preserves the last visible registry while refreshing; expiry, sign-out, identity replacement and explicit schema cleanup clear it. Failed registry reads display an error or partial-list warning and are not proof that artifacts were deleted.

### Semantic validation scope

RDFLib remains required for RDF/XML, Turtle, JSON-LD, graph operations and serialization, including paths used inside Semantica 0.6.7. Semantica provides structural checks and SHACL data validation. Neither successful parsing nor a structural/SHACL result proves full OWL-DL logical consistency. EIF now includes a separate HermiT worker; capability `owl_dl_consistency_supported` is true only when Java 17+ and the digest-verified worker are available. Ordinary asserted inspection still returns `consistency_verified=false`; an explicit consistency check has its own executed result and artifact/foundation scope.

After an upgrade, follow [Semantic evidence in engineering work](docs/SEMANTIC_DECISION_LOOP.md) to verify the closed review loop. Deploy the complete source release, then run the normal repository-root `deploy/update-eif.ps1` path to verify the runtime, rebuild the frontend and restart services. This change requires no new SQL migration or database reset. Preserve the complete foundation bundle and verified reasoner JAR/manifest. Restart the owning services after updating code; do not copy only the frontend. Existing agent investigations pin source and semantic dependency revisions and can require a new review after an upgrade. Use the current-evidence endpoint before claiming a prior check still applies. Product and Data Flow model panels are advisory; existing approved semantic-release, instance-validation and delivery-receipt checks remain separate.

Do not remove RDFLib from requirements or relabel structural validation as a reasoner result. See [embedded foundation and OWL-DL operation](docs/EMBEDDED_SEMANTIC_FOUNDATION.md) for the bundled IDO/EIF vocabulary, Java prerequisite, build/release sequence, offline import rules, memory/deadline bounds and agent/UI behavior. Timeouts, missing imports and unsupported inputs never become successful consistency checks. Existing customer ontologies are not automatically remapped or certified by this update.

### Schema upload configuration

For generated-output limits, see [large ontology configuration](docs/installation/OPERATOR_REFERENCE.md#large-ontology-configuration). For supplier schema URLs, offline companions, examples and network limits, see [XSD schemas with remote dependencies](docs/installation/OPERATOR_REFERENCE.md#xsd-schemas-with-remote-dependencies). Supply local companions when remote access is unavailable; do not publish an incomplete schema set.

### Installation and service error recovery

For schema update failures, follow [PostgreSQL migration error records](docs/installation/OPERATOR_REFERENCE.md#postgresql-migration-error-records). Logs retain the migration filename, SQLSTATE and available database-object identifiers; PowerShell errors retain their original source location and stack.

**Import task snapshot reports `WinError 5` / access denied:** this release uses unique temporary files, OS-managed task locks and bounded sharing retries. It retains the last committed snapshot and its matching parsed rows if replacement fails. Persistent failures are reported as a storage warning; a failure during graph loading leaves the outcome requiring review rather than automatically offering a duplicate load. Existing task snapshots and legacy parsed-row pointers remain readable; no history reset is required.

If the error persists after update, check **Modify** permission on `E:\App\PMem\uploads\.import_tasks` for the account actually running ingestion, including its existing files. Check antivirus/backup/file-viewer locks using your Windows administration tools. Do not delete task JSON or lock files to bypass an active operation, grant access to Everyone, or rerun an uncertain graph commit. OS locks release when the owning process exits; an old lock-file name alone does not indicate an active lock. Review the retained task and graph outcome after storage is repaired. Full Import cleanup still removes task-owned sidecars after its normal quiescence checks.

Setup retains timestamped `.log` and `.jsonl` files in `logs/installation/runs` and reports the exact log path. Dependency and service startup logs are retained under `logs/installation`; consult the reported paths. Installation logging redacts credentials; still review diagnostic bundles before sharing externally.

| Symptom | Next action |
| --- | --- |
| PowerShell blocked | Use deploy/Setup-EIF.cmd. If signing policy overrides process bypass, obtain an approved release from the administrator. |
| Python/Node/npm rejected | Install the required version. Setup accepts `-Python` for an explicit executable; Node discovery settings are in the operator reference. |
| PostgreSQL timeout/refused | Check server availability, configured database, user, TLS and role privileges. |
| PostgreSQL migration failed | Read the structured SQLSTATE/action, correct privileges or incompatible schema, then retry setup with the database/configuration retained. |
| Application key mismatch | Guided Synchronize updates supplied profiles from root `.env.local`. Validate mode and the advanced installer reject differing keys; preserve the original file or deliberately select synchronization. |
| Engineering conversion result exceeds its limit | Generated output is separate from upload size. The worker spools its result to a temporary file and checks `ENGINEERING_CONVERSION_MAX_RESULT_BYTES` before decoding. Default: 268435456 bytes (256 MiB); maximum: 1073741824 bytes (1 GiB). If necessary, set a larger integer in root `.env.local` within server memory capacity and restart the backend, or narrow the schema set. Conversion failure occurs before ontology registration. |
| Script not found | First change to the release root; verify the exact `.ps1`/`.cmd` path. Restore the complete matching release if missing. |
| Neo4j unavailable | Check the selected database, URI, credentials and TLS. |
| Process inspection or PID identity rejected | Use an account permitted to inspect processes/listeners. Inspect the recorded process; never kill unrelated PIDs or bypass ownership checks. |
| Installation fails | Correct the first error in the audit log, then rerun the same launcher. Failed preflight leaves PMem running; failures after shutdown can leave it stopped until repaired. |
| Browser cannot connect | Check frontend/backend readiness and the configured authentication/routing mode. Run diagnostics below. |
| Public frontend loads but API calls to `10.x.x.x:8011` / `:8012` time out | Browser routing still points at private services. Follow the public gateway procedure above, verify proxy routes, restart the frontend launcher and hard-refresh. Increasing request timeouts or changing database indexes does not repair unreachable routing. |
| LLM returns 429 | Check provider quota/rate limits or configure another working supported provider. AI acceptance remains incomplete. |
| STEP import validates but is absent from Neo4j | Open its **View Data Flow** link. Select an approved semantic release in **Approval & publication**, then publish the completed run. Validation is separate from graph publication; check the retained receipt before retrying a write. |
| CEIM batch exceeds its record bound | Validation and publication accept at most 50,000 entities plus relationships combined per batch. Upload byte limits are separate. Use a supported partitioned workflow or a smaller source export; do not truncate the normalized batch and claim a complete import. |
| STEP DATA section is missing ENDSEC | Check the original source ends with `ENDSEC;` and `END-ISO-10303-21;`. A truncated export requires re-export from the source application. |
| Governed source import times out before returning a run ID | Inspect retained Data Flow runs and source artifacts before retrying. Very large synchronous STEP parsing remains a scalability constraint; a timeout is not evidence of a successful or failed graph write. |

Read-only diagnostics from the release root:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\diagnose-eif.ps1 -Phase Package
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\diagnose-eif.ps1 -Phase All -EnvFile .\.env.local
```

`Package` validates files offline. `All` also requires configured dependencies and running services. Readiness does not establish that every business workflow passed.

Bounded semantic-source validation can run with `EIF_SPARK_ENABLED=false`; Spark-specific distributed jobs still require the optional Spark runtime. Canonical publications use document-specific snapshot scopes by default, so separate component files do not replace each other. Existing publication intents retain their original destination. Ontology registration/publication and linking source instances to ontology classes are separate workflows; an AP242 filename alone does not establish semantic alignment.

Root update and diagnostic commands retain audit logs under `logs/installation/runs`, use process-scoped execution-policy handling and preserve their selected environment/Python arguments. When using a custom `-EnvFile`, early audit messages redact secrets from that file as well as the default server file. These logs are operational evidence; maintenance does not automatically erase them.

For release-specific qualification, see [advanced operations](docs/installation/OPERATOR_REFERENCE.md#advanced-operations-and-release-specific-checks).
