# PostgreSQL application tables and columns

The authoritative DDL is the versioned SQL in
[`deploy/infra/postgres/migrations/`](migrations/). The Python runner automatically
discovers files named `NNN_lowercase_name.sql`; do not copy table creation into
service code or edit a released file. Versions 1-10 are
applied in ascending order inside a transaction protected by an advisory lock.
The schema name is `DEPO_DATABASE_SCHEMA` (default `eif`).

| Relation | Columns and PostgreSQL types | Constraints/defaults |
| --- | --- | --- |
| `eif_schema_migrations` | `version integer`, `name text`, `checksum text`, `applied_at timestamptz` | PK `version`; timestamp defaults to `now()`; runner verifies SQL checksums |
| `eif_api_credentials` | `profile text`, `salt text`, `digest text`, `actor text`, `expires_at timestamptz`, `revoked boolean`, `updated_at timestamptz` | PK `profile`; nonempty actor; salt/digest length checks; optional expiry; revoked defaults to false |
| `eif_api_credential_events` | `event_id bigint`, `profile text`, `action text`, `actor text`, `created_at timestamptz` | Identity PK `event_id`; action is bootstrap, rotate or revoke; timestamp defaults to `now()` |
| `eif_registry` | `namespace text`, `key text`, `value jsonb`, `updated_at timestamptz` | PK `(namespace,key)`; timestamp defaults to `now()` |
| `eif_runtime_state` | `kind text`, `key text`, `value jsonb`, `updated_at double precision` | PK `(kind,key)`; caller supplies epoch timestamp |
| `eif_chat_messages` | `session_id text`, `message_id bigserial`, `role text`, `content text`, `created_at double precision` | PK `message_id`; index `(session_id,message_id)`; caller supplies epoch timestamp |
| `eif_rate_limits` | `client_key text`, `created_at double precision` | Index `(client_key,created_at)`; no primary key |
| `eif_metadata_assets` | `asset_id text`, `revision integer`, `value jsonb`, `updated_at timestamptz` | PK `asset_id`; revision > 0; JSON must be an object; timestamp defaults to `now()` |
| `eif_metadata_events` | `event_id text`, `asset_id text`, `revision integer`, `value jsonb`, `created_at timestamptz` | PK `event_id`; FK to assets; unique `(asset_id,revision)`; JSON object check; timestamp defaults to `now()` |
| `eif_metadata_outbox` | `event_id text`, `status text`, `created_at timestamptz` | PK/FK to events; status `pending` or `published`, default `pending`; timestamp defaults to `now()`; partial index for pending records |

Table columns above are NOT NULL except credential `expires_at` and migration
`checksum` (legacy rows require explicit checksum adoption before upgrade). `bigserial`
creates a bigint column with an owned sequence. Migration 5 enforces a positive
revision on `eif_metadata_events` so invalid history cannot be appended.

The `eif_ontology_analytics` **view** projects `eif_registry` entries in namespace
`ontology_catalog`. Text columns: `ontology_id`, `ontology_name`, `lifecycle_status`,
`semantic_completeness`, `schema_set_digest`, `analytics_profile_artifact_id`.
Numeric columns: `triples`, `classes`, `object_properties`, `datatype_properties`.
Missing JSON fields may produce NULL view values. It is not a writable base table.

Bridge jobs, agentic workflow runs, catalog records and other control-plane
documents share `eif_registry` through namespaces. Their JSON properties are
not separate SQL columns. No per-service or per-candidate tables must be created.

## Initialize or upgrade

Provision the database/login/schema first using [INSTALLATION.md](../../../INSTALLATION.md),
install backend dependencies, and configure root `.env.local`. Back up existing
customer data before an upgrade. With the database already running:

The application role must be able to connect and migrate its dedicated schema.
Run this once as the PostgreSQL administrator in pgAdmin Query Tool, replacing
`depo_app` and `semantic` when the customer uses different names:

```sql
GRANT CONNECT ON DATABASE depo TO depo_app;
GRANT USAGE, CREATE ON SCHEMA semantic TO depo_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA semantic TO depo_app;
GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA semantic TO depo_app;
```

If the schema does not exist, the administrator should first run
`CREATE SCHEMA semantic AUTHORIZATION depo_app;`. The migration command emits a
sanitized `sqlstate` and a corrective `action` when authentication, networking,
privileges, existing data, or untracked objects prevent an upgrade.

On the application VM, confirm the actual `DEPO_DATABASE_URL` can log in
before running DDL. This check works even when the schema is still empty:

```powershell
.\deploy\infra\postgres\test-postgres-connectivity.ps1 -EnvFile .env.local
```

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\postgres\update-postgres-schema.ps1 -EnvFile .env.local
if ($LASTEXITCODE -ne 0) { throw 'Migration or schema verification failed.' }
```

This applies pending migrations and checks 10 tables plus 1 view, all 53 column
names/types, 22 critical constraints, 9 operational indexes, and recorded
migration versions. It requires the DBA-provisioned schema; it does not create
the PostgreSQL server, login, database or schema, and does not erase data. Start and ReleasePreflight
also run this migration/verification step. A check failure stops startup; do not
drop/recreate tables or edit migration history to conceal a mismatch.

To verify an existing schema without DDL or data writes:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy\infra\postgres\test-postgres-schema.ps1 -EnvFile .env.local
if ($LASTEXITCODE -ne 0) { throw 'Schema verification failed.' }
```

Existing application tables must be owned by the migration role (or an
owner role whose privileges it inherits). Table DML grants alone do not permit ALTER TABLE.
The existing `eif_ontology_analytics` view requires `SELECT`, not ownership:
current migrations create it once and do not alter it on upgrades. A readable
view owned by the DBA therefore does not block installation. If read access is
missing, the DBA can run `GRANT SELECT ON semantic.eif_ontology_analytics TO depo_app;`
using the actual configured schema and migration role. No ownership transfer or
view recreation is needed. Future migrations that alter views must validate
the required ownership for those operations.
Have the DBA review object ownership before upgrading an older installation;
do not grant administrator privileges to the application to bypass this check.

For DBA inspection, run `\dt semantic.*`, `\dv semantic.*` and
`\d+ semantic.eif_registry` in authenticated `psql`, substituting the configured
schema. The automated check verifies names/types, critical constraints,
operational indexes and migration history, but not all privileges or customer
data. Inspect those and
perform a backup/restore drill as part of release acceptance. Downgrade/rollback
requires the agreed backup recovery procedure; there is no automatic down migration.


## Current environment configuration reference

For current `.env.local` ownership, copy-and-paste update commands, central credential synchronization and Ollama REST settings, use the [environment configuration reference](../../../deliverables/DEPO_Environment_Configuration_Reference.md#applying-environment-configuration-in-sequence). Use the selected root server file consistently; never copy its secrets into public frontend variables. The [installation guide](../../../INSTALLATION.md) defines the complete deployment sequence.

Migration 011 adds the source identity lookup index used by ontology registration
retries. The schema verifier checks its table, column order, expression and valid/
ready state. Existing migration files remain immutable.

## Recreate a dedicated EIF schema

The EIF baseline creates `eif_*` relations for control-plane state, credentials,
semantic datasets, reporting, Engineering ODS, analytics dimensions, facts and
KPIs. Data product records and workflow state are stored through the EIF registry.
This baseline changes migration checksums. Do not apply it over a legacy DEPO
migration history.

Stop the application services, back up the target, and check for dependent objects
outside the target schema before executing. The configured PostgreSQL role must
own the target schema if it exists and have CREATE on the database. The reset
uses DROP SCHEMA CASCADE and creates the new schema and migrations in one transaction.
The preview is read-only.

```powershell
.\deploy\infra\postgres\reset-eif-schema.ps1 -Schema eif
.\deploy\infra\postgres\reset-eif-schema.ps1 -Schema eif -Execute -ConfirmTarget 'database-name/eif'
```

Use the exact target printed by the preview and point DEPO_DATABASE_SCHEMA to
the recreated schema before startup. Legacy data in a differently named schema
remains in that schema. This reset targets one dedicated PostgreSQL schema.
External analytics projections, Neo4j, and file artifact stores have separate
lifecycles. Re-ingest or rebuild ODS, products, reporting feeds and KPIs after reset.
