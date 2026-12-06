# Prerequisites and database setup

Detailed reference for the installation runbook ([INSTALLATION.md](../../INSTALLATION.md), steps 1.2 and 1.3). Follow the steps in the runbook; use this page for the full installer names, source builds, TLS settings and the pgAdmin alternative.

**Building a release from GitHub source:** the generated JAR is absent from a clone and GitHub's source ZIP. In the source checkout, run `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\reasoner\build.ps1` after completing [Windows JDK and Maven setup](../EMBEDDED_SEMANTIC_FOUNDATION.md#windows-jdk-and-maven-setup). Review the generated manifest, then run `python .\deploy\infra\deployment\build-release-package.py --output <new-archive.zip>` from the clean, reviewed checkout. Setup checks the worker and Java source hashes before stopping services or applying migrations. For upgrades, complete section 5's backups before replacing files.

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

`deploy\Setup-EIF.cmd` offers this build automatically when the JAR is missing and both `mvn.cmd` and `javac` are on `PATH`.

**Database servers.** PostgreSQL 16 and Neo4j normally run on separate servers managed by the customer; this guide does not install them. Collect their host, port, user and password before Setup.

#### Network without SSL/TLS

Remote PostgreSQL and Neo4j connections are encrypted by default (`sslmode=require`, `bolt+s://`). If the customer's servers have no SSL/TLS, PostgreSQL rejects the connection with `server does not support SSL, but SSL was required` (or `server closed the connection unexpectedly`). Check with:

```powershell
psql "host=<db-host> port=5432 dbname=eif user=eif_app sslmode=require gssencmode=disable" -c "select 1;"
```

**New installation:** Setup asks *Do the PostgreSQL and Neo4j servers support SSL/TLS?* Answer `n`, type `YES` to confirm, and enter the Neo4j URI as `bolt://<host>:7687`. `deploy\Setup-EIF.cmd` asks the same for PostgreSQL before creating the database.

**Existing `.env.local`:** edit these settings, then run `deploy\Setup-EIF.cmd` again:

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
psql -U postgres -v eif_role=eif_app -v eif_database=eif -v eif_schema=eif -f .\deploy\infra\postgres\create-eif-database.sql
```

If the administrator cannot connect from the EIF server, run the same file in `psql` on the database server itself. **Allow the EIF server in `pg_hba.conf`** on the database server (find it with `SHOW hba_file;`), add `host  eif  eif_app  <EIF server IP>/32  scram-sha-256` (`md5` for older password hashes), then run `SELECT pg_reload_conf();`. Without this line the connection fails with `no pg_hba.conf entry for host`. Test from the EIF server before Setup: `psql "host=<db-host> port=5432 dbname=eif user=eif_app sslmode=require" -c "select 1;"` must print `1` (use `sslmode=disable gssencmode=disable` on a network without SSL). `deploy\Setup-EIF.cmd` runs the same test against `EIF_DATABASE_URL` and reports the exact cause.

It prompts for the new role's password only when the role is new. An existing role or database is reused unchanged. An existing schema is dropped and recreated only when the same name is also passed as `confirm_drop_schema`; without it the script stops and changes nothing. That drop permanently deletes the schema's data, so back up first. For a database you do not administer, a DBA creates the equivalent role, database and schema named by `EIF_DATABASE_SCHEMA` (default `eif`) (see the [operator reference](OPERATOR_REFERENCE.md)). Then set `EIF_DATABASE_URL=postgresql://eif_app:<URL-encoded password>@<host>:5432/eif?sslmode=disable` in `.env.local` (`sslmode=verify-full` with the CA certificate for a remote or managed database). Setup's migration stage then creates the tables, and `deploy\infra\postgres\test-postgres-schema.ps1` checks the result.

### Alternative: create the database with pgAdmin 4

Run this on the database server or an administrator workstation. The result matches `create-eif-database.sql`, so use the same names as step 1.3 (schema `eif` by default).


1. In pgAdmin, connect to the server as `postgres`. If pgAdmin runs on the database server itself, use host `localhost`.
2. **Create the login:** right-click **Login/Group Roles ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ Create ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ Login/Group Role**. General: Name `eif_app`. Definition: Password (twice). Privileges: **Can login? = Yes**; all other switches No. Save.
3. **Create the database:** right-click **Databases ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ Create ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ Database**. Database `eif`, Owner `postgres`. Save.
4. Select database `eif`, open **Tools ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ Query Tool**, and run:
   ```sql
   REVOKE ALL ON DATABASE eif FROM PUBLIC;
   GRANT CONNECT ON DATABASE eif TO eif_app;
   REVOKE CREATE ON SCHEMA public FROM PUBLIC;
   CREATE SCHEMA eif AUTHORIZATION eif_app;
   ```
5. **Check** in the same Query Tool. Expected: `eif_app | t | SCRAM-SHA-256$` and `eif | eif_app`:
   ```sql
   SELECT rolname, rolcanlogin, left(rolpassword, 14) AS hash_type FROM pg_authid WHERE rolname = 'eif_app';
   SELECT nspname, pg_get_userbyid(nspowner) AS owner FROM pg_namespace WHERE nspname = 'eif';
   ```
   If `hash_type` starts with `md5`, run `SET password_encryption = 'scram-sha-256';` and set the password again in step 2, or use `md5` in the `pg_hba.conf` line.
6. **Allow the EIF server:** in the Query Tool run `SHOW hba_file;`, open that file in Notepad as administrator, add `host  eif  eif_app  <EIF server IP>/32  scram-sha-256` above any reject rule, save, then run:
   ```sql
   SELECT line_number, error FROM pg_hba_file_rules WHERE error IS NOT NULL;
   SELECT pg_reload_conf();
   ```
   The first query must return no rows. Use `host`, not `hostssl`, on a network without SSL.
7. **Test from pgAdmin as `eif_app`** (optional): register a second server with user `eif_app`, database `eif`, SSL mode `Disable` on a network without SSL, and run `SELECT current_database(), current_user;`. A pgAdmin login proves the password; only `psql` or `deploy\Setup-EIF.cmd` run on the EIF server proves that server is allowed.

More pgAdmin checks (privileges, existing tables, upgrades): [operator reference ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â§1.1.1](OPERATOR_REFERENCE.md#111-test-the-remote-postgresql-connection-with-pgadmin-4) and [PostgreSQL schema](../../deploy/infra/postgres/SCHEMA.md).

Setup discovers PATH tools and supported adjacent portable Python312/NodeJS folders. It checks versions before installing dependencies. It does not install database engines or create database users. Provision those first using the operator reference. Dependency installation needs access to the package sources configured for your deployment.
