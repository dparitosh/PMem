-- Run interactively as the PostgreSQL administrator, from the release root:
-- psql -U postgres -v eif_role=eif_app -v eif_database=eif -v eif_schema=eif -f create-eif-database.sql
-- eif_schema must equal EIF_DATABASE_SCHEMA in the root .env.local.
--
-- New installation: creates the role, database and schema.
-- Existing schema: DROPPED AND RECREATED only when the same schema name is also
-- passed as confirm_drop_schema. This permanently deletes every table and row in
-- that schema. Without confirmation the script stops and reports the table count.
--   psql ... -v confirm_drop_schema=eif -f create-eif-database.sql
-- An existing role or database is reused unchanged; a role's password and grants
-- are never reset by this script.
\set ON_ERROR_STOP on
SET password_encryption = 'scram-sha-256';

\if :{?eif_role}
\else
  \echo 'ERROR: pass -v eif_role=<application-role>'
  \quit 3
\endif
\if :{?eif_database}
\else
  \echo 'ERROR: pass -v eif_database=<database-name>'
  \quit 3
\endif
\if :{?eif_schema}
\else
  \echo 'ERROR: pass -v eif_schema=<schema-name>'
  \quit 3
\endif

-- An existing role keeps its password and grants; it is never reset here.
SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'eif_role') AS role_exists \gset
\if :role_exists
  \echo 'Role' :'eif_role' 'exists; password and grants are unchanged.'
\else
  CREATE ROLE :"eif_role" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
  \password :"eif_role"
\endif

-- Keep database ownership with the administrator. EIF owns only its
-- dedicated application schema and cannot administer the whole database.
-- An existing database is reused without changing its owner or privileges.
SELECT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'eif_database') AS database_exists \gset
\if :database_exists
  \echo 'Database' :'eif_database' 'exists; reusing it.'
\else
  CREATE DATABASE :"eif_database";
  REVOKE ALL ON DATABASE :"eif_database" FROM PUBLIC;
\endif
\connect :"eif_database"
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

-- Existing schema handling.
SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = :'eif_schema') AS schema_exists \gset
\if :schema_exists
  SELECT count(*) AS existing_tables FROM information_schema.tables WHERE table_schema = :'eif_schema' \gset
  \echo 'Schema' :'eif_schema' 'exists with' :existing_tables 'table(s).'
  \if :{?confirm_drop_schema}
    SELECT (:'confirm_drop_schema' = :'eif_schema') AS drop_confirmed \gset
  \else
    \set drop_confirmed false
  \endif
  \if :drop_confirmed
    \echo 'Confirmed: dropping and recreating schema' :'eif_schema' '(all its data is deleted).'
    DROP SCHEMA :"eif_schema" CASCADE;
  \else
    \echo 'ERROR: schema' :'eif_schema' 'already exists and holds' :existing_tables 'table(s).'
    \echo 'Nothing was changed. To drop and recreate it, rerun with: -v confirm_drop_schema=' :'eif_schema'
    \quit 4
  \endif
\endif

CREATE SCHEMA :"eif_schema" AUTHORIZATION :"eif_role";
GRANT CONNECT ON DATABASE :"eif_database" TO :"eif_role";
