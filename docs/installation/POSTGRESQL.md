# PostgreSQL: ordered steps and scripts

This is the single sequence for PostgreSQL in a customer installation. The runbook ([INSTALLATION.md](../../INSTALLATION.md), step 1.3) links here. Run the steps in order. Each step names the script, the expected result and the next step.

Names used below (defaults; change them only in both places):

| Setting | Default | Where it is set |
| --- | --- | --- |
| Database | `eif` | `EIF_DATABASE_URL` in root `.env.local` |
| Application role | `eif_app` | `EIF_DATABASE_URL` |
| Schema | `eif` | `EIF_DATABASE_SCHEMA` in root `.env.local` (must equal the schema created in step P1) |

## Who runs what

| Actor | Steps |
| --- | --- |
| Database administrator (`postgres` or equivalent, on the database server or with `psql` access) | P1, P2 |
| Installer operator (on the EIF server, from the release root) | P3, P4, P5 |
| Optional, owner of the EIF database | P6 |
| Destructive, only with an explicit decision | P7 |

## P1. Create the role, database and schema (first installation only)

Run once, as the PostgreSQL administrator, from the release root:

```powershell
psql -h <db-host> -p 5432 -U postgres -v eif_role=eif_app -v eif_database=eif -v eif_schema=eif -f .\deploy\infra\postgres\create-eif-database.sql
```

- The script prompts for the new role's password. The password is never written to a file.
- **Expected:** the script ends without an error. It creates the role, the database and the schema named by `eif_schema`.
- **Existing role and database:** reused unchanged; the role's password and grants are not reset.
- **Existing schema:** not dropped unless you pass the same schema name as `confirm_drop_schema`. Without it the script stops, reports the table count and changes nothing. With it, the script drops the schema and every table and row in it, then recreates the empty schema. **This permanently deletes that data.** Back up first.
  ```powershell
  psql -h <db-host> -p 5432 -U postgres -v eif_role=eif_app -v eif_database=eif -v eif_schema=eif -v confirm_drop_schema=eif -f .\deploy\infra\postgres\create-eif-database.sql
  ```
- **Next:** P2.

## P2. Allow the EIF server to connect

On the database server, find the authentication file with `SHOW hba_file;`. Add this line above any `reject` rule:

```text
host  eif  eif_app  <EIF server IP>/32  scram-sha-256
```

Then run `SELECT pg_reload_conf();`. **Expected:** `t`. Without this line the EIF server fails with `no pg_hba.conf entry for host`. A network without SSL uses `host`; see [Prerequisites and database setup](DATABASE_AND_PREREQUISITES.md#network-without-ssltls).

- **Next:** P3.

## P3. Test the connection from the EIF server

From the release root, with the root `.env.local` containing `EIF_DATABASE_URL`:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\postgres\test-postgres-connectivity.ps1 -EnvFile .env.local
```

Add `-NetworkCheck` to test the TCP path before the login.

- **Expected:** the command exits without an error. It does not create or check tables.
- **Fails** with a structured error. Correct the host, port, role, password, `pg_hba.conf` line or SSL mode, then rerun this step.
- **Requires** the backend runtime (`backend\.dt_venv`), which Setup creates. On a first installation, run P3 after the runtime exists, or use the psql check in [Prerequisites and database setup](DATABASE_AND_PREREQUISITES.md).
- **Next:** P4.

## P4. Apply the schema migrations

Setup applies the migrations as part of installation (section 2 of the runbook, stage 5). No separate command is needed for a new installation.

For an existing deployment, after placing the matching release files, run:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\postgres\update-postgres-schema.ps1 -EnvFile .env.local
```

- **Expected:** pending migrations are applied in order, each recorded in `eif_schema_migrations` in the configured schema. Migrations are transactional and serialized by an advisory lock.
- **Fails** with the migration file name and SQLSTATE. Correct the cause, then rerun. Migrations already recorded are not applied again.
- **Next:** P5.

## P5. Verify the schema (read-only)

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\postgres\test-postgres-schema.ps1 -EnvFile .env.local
```

- **Expected:** the expected tables, columns, constraints, indexes and the full migration history are present. The script writes nothing.
- **Next:** continue with section 2.4 of the runbook. Setup's own installation is complete only when its stages pass.

## P6. Optional: enable analytics

Only for an existing deployment that uses analytics, run as the owner of the EIF database. Review the script first: it allows the role to create schemas in this database. It does not grant superuser or role administration.

```powershell
psql -h <db-host> -p 5432 -U postgres -d eif -v eif_role=eif_app -f .\deploy\infra\postgres\enable-eif-analytics.sql
```

- **Expected:** the transaction commits without an error.

## P7. Reset the schema (destructive; not part of installation)

Use this only when a test or an approved operation requires the EIF schema to be erased. It deletes application data in the schema.

1. **Preview** (changes nothing). Without `-Execute`, the script shows what it would delete:

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\postgres\reset-eif-schema.ps1 -EnvFile .env.local
   ```

2. **Execute** only after reviewing the preview. Supply the exact database and schema as `-ConfirmTarget`:

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\postgres\reset-eif-schema.ps1 -EnvFile .env.local -Execute -ConfirmTarget '<database>/<schema>'
   ```

- **Fails** without `-ConfirmTarget`. A failed operation commits no partial reset.
- For a whole-application reset that keeps the schema, use the Admin vanilla reset ([VANILLA_RESET.md](../VANILLA_RESET.md)).

## Scripts for tests only (not for customers)

- `deploy/infra/postgres/create-eif-test-database.sql` creates the acceptance database `eif_acceptance_test` for the regression suite. It refuses to overwrite an existing database.

## Starting a PostgreSQL server (only when the customer has no server)

The runbook assumes an existing PostgreSQL 16 server. If one must be created on the same machine:

- `deploy/infra/windows/initialize-eif-postgres.ps1` creates a new cluster. It refuses an existing data directory.
- `deploy/infra/windows/start-eif-postgres.ps1` is called by the lifecycle scripts. It starts the server according to `EIF_POSTGRES_MODE` (`external`, `service` or `portable`) and never selects an instance automatically.

## If something fails

| Symptom | Step | Action |
| --- | --- | --- |
| `Configured PostgreSQL schema '<name>' does not exist` | P1 or P4 | The schema name in `EIF_DATABASE_SCHEMA` differs from step P1. Make them equal, then rerun. |
| `Legacy PostgreSQL schema detected` | P1 or P4 | The schema holds a `depo_schema_migrations` table from the pre-EIF release. Use a new schema name in `EIF_DATABASE_SCHEMA` and run P1 for it, or reset the old schema with P7 after a backup. An existing `eif_schema_migrations` table is normal and does not cause this error. |
| `no pg_hba.conf entry for host` | P2 | Add the `pg_hba.conf` line and reload. |
| `password authentication failed` | P3 | Correct the password in `EIF_DATABASE_URL` (URL-encode special characters). |
| `permission denied` during migration | P4 | The role lacks `USAGE, CREATE` on the schema. Ask the administrator to grant them. |
