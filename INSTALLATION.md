# Engineering Intelligence Fabric customer installation

## Start here: local or gateway?

**A normal local installation does not need an API gateway URL or subscription key.** Use `EIF_ROUTING_MODE=local` and leave `EIF_API_GATEWAY_URL` and `EIF_APIM_SUBSCRIPTION_KEY` empty.

For remote access through Azure API Management, complete the separate [API gateway setup](docs/installation/API_GATEWAY_SETUP.md): provision/reach APIM, register the ten services, configure a product/subscription and policies, then switch routing. The gateway base normally looks like `https://<apim-name>.azure-api.net`; it is not the frontend, developer portal or LLM URL. Obtain the subscription key from that APIM instance's active API/product subscription, not from Nexus.

Use the concise [configuration guide](docs/installation/CONFIGURATION.md) for listener, routing, authentication and secret ownership. Installation/update scripts do not provision Azure gateway resources or issue subscription keys. The longer operator reference is supplementary; follow this runbook for the installation sequence.

Follow this runbook in order. Commands use `E:\App\PMem` as the example release root; replace that directory with your installation location. Use **deploy/Setup-EIF.cmd** for Windows installation, update, repair, Start, Stop and Restart. Linux, gateways, remote databases and optional components have separate procedures in the [operator reference](docs/installation/OPERATOR_REFERENCE.md).

## One-click installation and verification

After extracting the customer release ZIP, double-click **`Install-EIF.cmd`** in its top folder. It works in three phases:

1. **Diagnostics first (no changes).** Every check runs and all problems are listed together with their fixes:
   - Release package: required files, the OWL-DL worker JAR and package integrity (section 1.1).
   - Machine: administrator rights, free disk space (10 GB recommended), Python 3.12, Node.js 24+, Java 17+, `psql`, and whether the service ports (8010-8019 by default) and the frontend port are free.
   - Configuration and connections (when `.env.local` exists): settings validation, PostgreSQL port and login with the exact cause (missing role or database, `pg_hba.conf`, SSL, wrong password), Neo4j port and TLS settings, and the Ollama endpoint. The API gateway is reported as not required.
2. **Fixes it can apply**, each only after you answer `y`: build the missing JAR with Maven, or create the PostgreSQL role, database and `semantic` schema using the administrator login. Diagnostics then run again.
3. **Installation only when no check has failed:** Setup (`deploy\infra\windows\setup-eif.ps1 -Action Setup`: connection prompts, dependencies, migrations, credentials, services), the rule viewer, then verification of `/readyz` on all ten services, the frontend and the rule viewer.

Warnings (for example Ollama not reachable yet) are shown but do not block installation. Every run writes `logs\installation\install-report-<time>.txt` ending in `RESULT: PASS` or `RESULT: FAIL`.

| Command | Use |
| --- | --- |
| `Install-EIF.cmd -DiagnoseOnly` | Check a server before installation day; changes nothing |
| `Install-EIF.cmd` | Diagnose, fix, install and verify |
| `Install-EIF.cmd -VerifyOnly` | Recheck an installed system |

No API gateway is needed: the installer uses local routing (`EIF_ROUTING_MODE=local`) and never asks for a gateway URL or subscription key. Run it again after correcting a failure; completed stages are reused. `Install-EIF.cmd -VerifyOnly` repeats only the checks on an installed system. It does not install Python, Node.js, Java, PostgreSQL or Neo4j, and the business acceptance checks in section 3.1 remain a manual browser step. The sections below describe the same steps individually.

## Optional historical Engineering ODS evaluation data

For an Ollama-based customer sandbox, follow the [provider configuration and demo acceptance sequence](docs/installation/CONFIGURATION.md#customer-sandbox-ollama-and-engineering-ods-acceptance). Model discovery, inference capability, governed publication and analytics publication are separate gates. The independent [Engineering ODS toolkit](deploy/standalone/engineering_ods/README.md) generates historical case/options, current evaluation records and their contextual links. Run it outside application startup; it uses existing ontology and central CR/CO APIs. Setup and upgrade do not seed historical decisions, fabricate agent memory or publish evaluation data automatically. The package includes no previous environment registration state or credentials. Use the customer's configured ontology and OSLC endpoints and authorized stage identities.

Upgrade preflight reviews `deploy/infra/deployment/retired-files.json`. Only exact retired vendor hashes are eligible for cleanup after tracked services stop; customized/unknown versions are preserved for operator review. Configuration, credentials, databases, uploads and active regression tests are not cleanup targets. Git source retains regression suites; the customer runtime ZIP excludes backend/frontend development test files.

## 1. Prepare the machine

### 1.1 Check the complete release

**Install only from the customer release ZIP** (`EIF-customer-release-<commit>.zip`, supplied by the release maintainer). Do **not** install from a `git clone` or GitHub's **Code → Download ZIP**: those copies lack the generated OWL-DL worker, and Setup stops with `Missing OWL-DL worker`. A folder with no `.git` subfolder is not a checkout either, so `build-release-package.py` cannot run there.

Run these checks in order, in Windows PowerShell, on the installation machine:

| Step | Command | Expected |
| --- | --- | --- |
| 1. The ZIP is on this machine | `Get-Item E:\App\EIF-customer-release-*.zip` | One file, about 37 MB |
| 2. Extract it into a new folder | `Expand-Archive -Path <zip path> -DestinationPath E:\App\PMem -Force` | No error |
| 3. The folder is the release root | `Test-Path E:\App\PMem\deploy\Setup-EIF.cmd` | `True` (if `False`, the ZIP was extracted one folder deeper) |
| 4. The OWL-DL worker is present | `Test-Path E:\App\PMem\backend\ontology_service\resources\reasoner\depo-owl-dl.jar` | `True` |
| 5. The package is complete | `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\deployment\test-installation-package.ps1` (from the release root) | `{"status":"ok", ...}` |

If you are upgrading and already have a `.env.local`, copy it into the release root before Setup; a new folder otherwise starts with a new configuration.

**Before running Setup or Upgrade, extract the matching customer release ZIP.** Confirm it contains `backend/ontology_service/resources/reasoner/depo-owl-dl.jar` and the adjoining `manifest.json`. Customer ZIP recipients need no Maven build. OWL-DL execution requires Java 17 or later.

**Building a release from GitHub source:** the generated JAR is absent from a clone and GitHub's source ZIP. In the source checkout, run `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\reasoner\build.ps1` after completing [Windows JDK and Maven setup](docs/EMBEDDED_SEMANTIC_FOUNDATION.md#windows-jdk-and-maven-setup). Review the generated manifest, then run `python .\deploy\infra\deployment\build-release-package.py --output <new-archive.zip>` from the clean, reviewed checkout. Setup checks the worker and Java source hashes before stopping services or applying migrations. For upgrades, complete section 5's backups before replacing files.

| Exact relative path | Role |
| --- | --- |
| `deploy/Setup-EIF.cmd` | Customer menu; invokes Windows PowerShell with process execution-policy handling. |
| `deploy\infra\windows\setup-eif.ps1` | Guided configuration, upgrade preflight, tracked application shutdown and complete installation. |
| `deploy/install-eif.ps1` | Root orchestrator: dependencies, migrations, application credentials, graph schema and readiness. |
| `deploy\infra\windows\install-eif.ps1` | Internal dependency helper, called automatically. Do not run it as a complete installation. |
| `deploy\infra\deployment\services.json` | API and worker runtime manifest. |
| `backend\requirements-lock.txt`, `frontend\package-lock.json` | Reviewed dependency locks; keep these files with the release. |
| `deploy\infra\postgres\migrations\` | Versioned PostgreSQL migration `.sql` files. |

The two files named `deploy/install-eif.ps1` have different purposes. Run the customer launcher once; do not run both scripts manually.

### 1.2 Install and start prerequisites

#### Step-by-step prerequisite installation (Windows)

Install in this order, as an administrator, and open a **new** PowerShell window after each installer so `PATH` is refreshed. To refresh `PATH` in the current window instead:

```powershell
$env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')
```

| # | Component | Needed for | Install | Check |
| --- | --- | --- | --- | --- |
| 1 | Python 3.12, 64-bit | Always | python.org Windows installer; tick **Add python.exe to PATH** and install the **py launcher** | `py -3.12 --version` |
| 2 | Node.js 24 or later | Always | nodejs.org Windows `.msi` (LTS) with defaults | `node --version`; `npm --version` |
| 3 | Java 17 or later | Always (OWL-DL consistency checks) | Eclipse Temurin JDK `.msi` from adoptium.net; enable **Set JAVA_HOME** and **Add to PATH** | `java -version` |
| 4 | PostgreSQL client `psql` | Creating the database from this machine | PostgreSQL Windows installer, **Command Line Tools** component only when the server is remote | `psql --version` |
| 5 | Maven 3.9 or later | Only when installing from a GitHub source download | Binary ZIP from maven.apache.org (check its SHA-512), extracted to `C:\Tools`; steps below | `mvn.cmd -version` |
| 6 | Git for Windows | Only when building a customer ZIP from source | git-scm.com installer with defaults | `git --version` |

Free distributions are named above. Oracle JDK requires a commercial licence.

**Maven, only for a GitHub source download** (the customer release ZIP already contains the built JAR):

```powershell
$zip = Get-ChildItem $env:USERPROFILE\Downloads -Filter "apache-maven-*-bin.zip" | Select-Object -First 1
Get-FileHash $zip.FullName -Algorithm SHA512   # compare with the SHA512 link on the download page
Expand-Archive $zip.FullName -DestinationPath C:\Tools -Force
$mvnBin = (Get-ChildItem C:\Tools -Directory -Filter "apache-maven-*" | Select-Object -First 1).FullName + '\bin'
[Environment]::SetEnvironmentVariable('Path', [Environment]::GetEnvironmentVariable('Path','User') + ";$mvnBin", 'User')
$env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')
if (-not $env:JAVA_HOME) { $env:JAVA_HOME = Split-Path (Split-Path (Get-Command java).Source) }
mvn.cmd -version
```

`mvn.cmd -version` must show Maven and Java 17 or later. On a restricted network, configure the organization's Maven mirror or proxy in `%USERPROFILE%\.m2\settings.xml`; the first build downloads dependencies.

**Building the OWL-DL worker in a source download** (Git is not needed for this):

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\reasoner\build.ps1
Test-Path .\backend\ontology_service\resources\reasoner\depo-owl-dl.jar   # must print True
```

`Install-EIF.cmd` offers this build automatically when the JAR is missing and both `mvn.cmd` and `javac` are on `PATH`.

**Database servers.** PostgreSQL 16 and Neo4j normally run on separate servers managed by the customer; this guide does not install them. Collect their host, port, user and password before Setup.

#### Network without SSL/TLS

Remote PostgreSQL and Neo4j connections are encrypted by default (`sslmode=require`, `bolt+s://`). If the customer's servers have no SSL/TLS, PostgreSQL rejects the connection with `server does not support SSL, but SSL was required` (or `server closed the connection unexpectedly`). Check with:

```powershell
psql "host=<db-host> port=5432 dbname=eif user=eif_app sslmode=require gssencmode=disable" -c "select 1;"
```

**New installation:** Setup asks *Do the PostgreSQL and Neo4j servers support SSL/TLS?* Answer `n`, type `YES` to confirm, and enter the Neo4j URI as `bolt://<host>:7687`. `Install-EIF.cmd` asks the same for PostgreSQL before creating the database.

**Existing `.env.local`:** edit these settings, then run `Install-EIF.cmd` again:

| Setting | Value |
| --- | --- |
| `EIF_DATABASE_URL` | ends with `?sslmode=disable&gssencmode=disable` |
| `NEO4J_URI` (and `NEO4J_URL` if present) | `bolt://<neo4j-host>:7687` |
| `NEO4J_TLS_MODE` | `disabled` |
| `NEO4J_ENCRYPTED` | `false` |

Passwords and engineering data then cross the network unencrypted. Use this only on a trusted private network, and record the customer's approval. When SSL/TLS is enabled later, switch back to `sslmode=require`, `bolt+s://`, `NEO4J_TLS_MODE=required` and `NEO4J_ENCRYPTED=true`; no reinstallation is needed.

| Prerequisite | Required before Setup |
| --- | --- |
| Windows access | The account can inspect processes and listeners using CIM/WMI and Get-NetTCPConnection. Use an authorized administrator session if host permissions require it. |
| Python | CPython 3.12, 64-bit. |
| Node.js | Version 24 or higher, with npm 10.2 or higher. |
| Java | Java 17 or later, 64-bit, on `PATH` (`java -version`). Needed by the OWL-DL worker for ontology consistency checks. Setup does not check it; without it those checks return `unknown`. A JDK and Maven are needed only to build a release from GitHub source. |
| PostgreSQL | PostgreSQL 16 running, with an existing application database and role permitted to run the documented schema migrations. |
| Neo4j | A running compatible database, with its URI, database name, user and password available. |
| Release files | Extract the complete matching release into a writable application directory, for example `D:\GenAI_Projects\Apps\PMem`. |
| AI features | A reachable LLM and embedding provider. Ollama needs the selected models installed locally; hosted providers need valid credentials and available quota. |

**Create the PostgreSQL database, role and schema (first installation only, before Setup).** Setup does not create them; it only applies the migrations in `deploy\infra\postgres\migrations\` (`000` to `021`) into an existing schema. As the PostgreSQL administrator, from the release root:

```powershell
psql -U postgres -v eif_role=eif_app -v eif_database=eif -v eif_schema=semantic -f .\deploy\infra\postgres\create-eif-database.sql
```

If the administrator cannot connect from the EIF server, run the same file in `psql` on the database server itself. **Allow the EIF server in `pg_hba.conf`** on the database server (find it with `SHOW hba_file;`), add `host  eif  eif_app  <EIF server IP>/32  scram-sha-256` (`md5` for older password hashes), then run `SELECT pg_reload_conf();`. Without this line the connection fails with `no pg_hba.conf entry for host`. Test from the EIF server before Setup: `psql "host=<db-host> port=5432 dbname=eif user=eif_app sslmode=require" -c "select 1;"` must print `1` (use `sslmode=disable gssencmode=disable` on a network without SSL). `Install-EIF.cmd` runs the same test against `EIF_DATABASE_URL` and reports the exact cause.

It prompts for the new role's password and fails if any of the objects already exist; never rerun it against an existing database. For a database you do not administer, a DBA creates the equivalent role, database and `semantic` schema (see the [operator reference](docs/installation/OPERATOR_REFERENCE.md)). Then set `EIF_DATABASE_URL=postgresql://eif_app:<URL-encoded password>@<host>:5432/eif?sslmode=disable` in `.env.local` (`sslmode=verify-full` with the CA certificate for a remote or managed database). Setup's migration stage then creates the tables, and `deploy\infra\postgres\test-postgres-schema.ps1` checks the result.

**Alternative: create the database with pgAdmin 4** (on the database server or an administrator workstation; same result as `create-eif-database.sql`):

1. In pgAdmin, connect to the server as `postgres`. If pgAdmin runs on the database server itself, use host `localhost`.
2. **Create the login:** right-click **Login/Group Roles → Create → Login/Group Role**. General: Name `eif_app`. Definition: Password (twice). Privileges: **Can login? = Yes**; all other switches No. Save.
3. **Create the database:** right-click **Databases → Create → Database**. Database `eif`, Owner `postgres`. Save.
4. Select database `eif`, open **Tools → Query Tool**, and run:
   ```sql
   REVOKE ALL ON DATABASE eif FROM PUBLIC;
   GRANT CONNECT ON DATABASE eif TO eif_app;
   REVOKE CREATE ON SCHEMA public FROM PUBLIC;
   CREATE SCHEMA semantic AUTHORIZATION eif_app;
   ```
5. **Check** in the same Query Tool. Expected: `eif_app | t | SCRAM-SHA-256$` and `semantic | eif_app`:
   ```sql
   SELECT rolname, rolcanlogin, left(rolpassword, 14) AS hash_type FROM pg_authid WHERE rolname = 'eif_app';
   SELECT nspname, pg_get_userbyid(nspowner) AS owner FROM pg_namespace WHERE nspname = 'semantic';
   ```
   If `hash_type` starts with `md5`, run `SET password_encryption = 'scram-sha-256';` and set the password again in step 2, or use `md5` in the `pg_hba.conf` line.
6. **Allow the EIF server:** in the Query Tool run `SHOW hba_file;`, open that file in Notepad as administrator, add `host  eif  eif_app  <EIF server IP>/32  scram-sha-256` above any reject rule, save, then run:
   ```sql
   SELECT line_number, error FROM pg_hba_file_rules WHERE error IS NOT NULL;
   SELECT pg_reload_conf();
   ```
   The first query must return no rows. Use `host`, not `hostssl`, on a network without SSL.
7. **Test from pgAdmin as `eif_app`** (optional): register a second server with user `eif_app`, database `eif`, SSL mode `Disable` on a network without SSL, and run `SELECT current_database(), current_user;`. A pgAdmin login proves the password; only `psql` or `Install-EIF.cmd` run on the EIF server proves that server is allowed.

More pgAdmin checks (privileges, existing tables, upgrades): [operator reference §1.1.1](docs/installation/OPERATOR_REFERENCE.md#111-test-the-remote-postgresql-connection-with-pgadmin-4) and [PostgreSQL schema](deploy/infra/postgres/SCHEMA.md).

Setup discovers PATH tools and supported adjacent portable Python312/NodeJS folders. It checks versions before installing dependencies. It does not install database engines or create database users. Provision those first using the operator reference. Dependency installation needs access to the package sources configured for your deployment.

### 1.3 Open the correct working directory

In Windows PowerShell, run this line **before** any relative-path command:

```powershell
Set-Location -LiteralPath 'E:\App\PMem'
```

Then check the release and prerequisites:

```powershell
Test-Path -LiteralPath '.\deploy\Setup-EIF.cmd'
py -3.12 --version
node --version
npm.cmd --version
```

Expected: `True`, Python 3.12.x, Node v24.x or newer, npm 10.2 or newer. Portable tools can use explicit paths; guided setup accepts `-Python 'C:\Path\To\Python312\python.exe'`. Setup does not install Python/Node engines or register every API as a Windows service.

## 2. Install

### 2.1 Choose the installation scenario

- **New installation:** complete section 1; have the existing PostgreSQL application database/role and running Neo4j connection ready. Setup prompts for connections and generates application keys.
- **Existing deployment:** back up and preserve root `.env.local`, `frontend\.env.local`, databases and durable artifacts as described in section 5. Keeping the original root file retains deployed application keys.

### 2.2 Launch setup

1. Open the extracted release folder and double-click **deploy/Setup-EIF.cmd**.
2. Choose **1 — Install / update / repair**.
3. On first use, enter the PostgreSQL and Neo4j connections. Password entry is hidden. Remote Neo4j connections require verified TLS.
4. Wait for setup to finish. It validates the release, configuration, prerequisites and artifact storage before stopping application processes. Existing deployments also receive read-only database upgrade checks before shutdown.
5. Confirm **EIF Windows installation completed successfully**, then open the frontend URL reported by the installer. The default workstation address is `http://127.0.0.1:3000/`. The port comes from `EIF_FRONTEND_PORT` in root `.env.local`; an environment installed beside another copy may use a different port (for example 3100). Always use the URL the installer reports.

Choose one method and wait for completion; do not run concurrent installers. From PowerShell, the equivalent setup command is:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\windows\setup-eif.ps1 -Action Setup
```

From Command Prompt, change both drive and directory before running the menu:

```bat
cd /d E:\App\PMem
deploy/Setup-EIF.cmd
```

### 2.3 Review configuration and credential policy

First-run connection values are validated before staged configuration is promoted. Password prompts are hidden; remote Neo4j requires verified TLS. Existing configuration files are reused. Set `SMRL_SOURCE_DIR` to your licensed ISO SMRL folder so setup loads only the AP242 ed. 5 and AP239 schema files the application needs (QIF 3.0 is bundled); list them first with `python deploy/infra/deployment/load-standard-schemas.py --list` and see [industry-standard schemas](docs/installation/OPERATOR_REFERENCE.md#industry-standard-schemas-ap242-ap239-qif).

Guided setup defaults to `-CredentialPolicy Synchronize`. When `AUTH_MODE=token` and `EIF_CREDENTIAL_STORE=postgres`, root `.env.local` supplies the desired application credentials. Missing profiles are created; changed keys or actor/expiry metadata are updated atomically; matching keys and omitted profiles are retained. Repeating setup with the same file does not rotate matching keys. Changed keys require dependent clients to reconnect.

To reject replacements instead, use this explicit validation command:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\windows\setup-eif.ps1 -Action Setup -CredentialPolicy Validate
```

The advanced root `deploy/install-eif.ps1` remains validation-only unless `-ReplaceExistingCredentials` is supplied. PostgreSQL schema migration and credential synchronization are separate stages. PostgreSQL stores salted key digests and cannot recover an old plaintext key into a lost environment file. Database passwords, Neo4j credentials and provider keys remain server configuration; they are not application credential profiles.

There are two configuration files:

- Root `.env.local`: database connections, server keys and provider settings. Keep it private.
- `frontend/.env.local`: public browser routing only. Never put provider keys, database passwords or Admin keys in frontend/VITE variables.

New workstation setup enables the loopback browser broker, so users do not paste an Admin key into the browser. Existing manual/gateway authentication settings are preserved. Manual delegated sessions are explained in the operator reference; do not repeat manual credential import after successful guided setup.

Every guided action starts PowerShell with process-scoped ExecutionPolicy Bypass. Machine policy is unchanged. If organization policy requires signed software, use an approved signed release; do not disable organization policy.

### Public access through APIM or a reverse proxy

Follow the [ordered gateway configuration and application-VM examples](docs/installation/OPERATOR_REFERENCE.md#public-access-through-apim-or-a-reverse-proxy). They separate public browser routing from private service addresses and include verification before restart.

### 2.4 Follow the stages and expected results

| Order | Installer action | Expected result |
| --- | --- | --- |
| 1 | Check release, configuration, Python/Node versions and writable artifact storage; existing deployments receive database upgrade preflight checks. | Preflight passes before application shutdown. |
| 2 | Stop tracked frontend/backend processes using ownership checks. | PostgreSQL and Neo4j servers remain running. |
| 3 | Install/reuse verified Python/npm dependencies and build frontend source. | Dependency checks pass; `frontend\dist\index.html` exists. |
| 4 | Start selected PostgreSQL runtime when configured; check connectivity and deployment mode. | Database is reachable and existing/new mode is reported. |
| 5 | Run PostgreSQL schema migrations through the lifecycle scripts. | Required migrations pass; the database is not recreated. |
| 6 | Apply the selected application credential policy. | Atomic validation/synchronization passes. |
| 7 | Provision/validate Neo4j schema and start APIs/workers. | Backend readiness passes. |
| 8 | Start/verify frontend and stage ontology upgrade review where applicable. | Actual frontend URL and installation success are printed. |

Expected final messages include `EIF Windows installation completed successfully` and `Setup finished`. Follow section 3 before treating the application workflow as accepted.

## 3. Verify the application

- Open the reported frontend URL and confirm services are available.
- Select an ontology and inspect its classes and namespaces.
- Import a test schema and its dependencies, review the draft, and verify its publication job and Neo4j graph after approval.
- Test an instance import, review its ontology links, and complete its approved graph load.
- Send a small request to the configured LLM. HTTP 429 or unavailable local models means AI verification is incomplete even if installation succeeded.

For model-assisted investigations, set `AGENTIC_MODEL_CONTEXT_TOKENS` in the repository-root `.env.local`
to the selected provider/model's verified usable context window before restarting services. The example
value is `32768`; this is a configuration limit, not automatic detection of the model's capacity.
Requests use a conservative UTF-8 token upper bound, reserving the requested completion and 2,048 tokens
for framing. Oversized prompts stop before inference; narrow the evidence/tool selection rather than
raising the limit above the model's supported window. Goal memory retains observation identities and
prioritizes recent results; omitted or partial results are explicitly marked. A `needs input` outcome
asks for missing source fields and performs no write. Supply them and start a new investigation.
Model summaries remain advisory: valid evidence references do not independently verify every claim.
Shared service credentials represent one principal; use individual identities for person-specific history.

### 3.1 Decision intelligence: change impact and engineering investigations

These features are part of the OEM NPI module and run in the agentic service. They are on by default.

**Settings** (root `.env.local`; the full list with comments is in `config/deployment.env.example`):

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
