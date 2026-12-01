-- First installation only. Run interactively as the PostgreSQL administrator:
-- psql -U postgres -v eif_role=eif_app -v eif_database=eif -v eif_schema=semantic -f create-eif-database.sql
-- Existing objects cause a failure; this never resets an existing role/password.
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

CREATE ROLE :"eif_role" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
\password :"eif_role"
-- Keep database ownership with the administrator. EIF owns only its
-- dedicated application schema and cannot administer the whole database.
CREATE DATABASE :"eif_database";
REVOKE ALL ON DATABASE :"eif_database" FROM PUBLIC;
\connect :"eif_database"
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA :"eif_schema" AUTHORIZATION :"eif_role";
GRANT CONNECT ON DATABASE :"eif_database" TO :"eif_role";
