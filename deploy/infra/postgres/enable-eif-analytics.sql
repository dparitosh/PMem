-- Optional analytics capability for an existing deployment.
-- Run as database owner with psql connected to the EIF application database:
-- psql -U postgres -d eif -v eif_role=eif_app -f enable-eif-analytics.sql
-- Review first: CREATE permits this role to create schemas in this database.
-- It does not grant superuser, role administration or database creation.
\set ON_ERROR_STOP on
\if :{?eif_role}
\else
  \echo 'ERROR: pass -v eif_role=<existing-application-role>'
  \quit 3
\endif
BEGIN;
SELECT current_database() AS eif_database \gset
GRANT CREATE ON DATABASE :"eif_database" TO :"eif_role";
COMMIT;
