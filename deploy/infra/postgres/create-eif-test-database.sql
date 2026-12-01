-- Run with psql as the PostgreSQL administrator:
-- psql -U postgres -v eif_role=eif_app -f create-eif-test-database.sql
-- Reuses an existing role; never changes its password or production grants.
\set ON_ERROR_STOP on
\if :{?eif_role}
\else
  \echo 'ERROR: pass -v eif_role=<existing-application-role>'
  \quit 3
\endif

-- Existing database causes a failure rather than overwriting test data.
CREATE DATABASE eif_acceptance_test;
REVOKE ALL ON DATABASE eif_acceptance_test FROM PUBLIC;
GRANT CONNECT, CREATE ON DATABASE eif_acceptance_test TO :"eif_role";
\connect eif_acceptance_test
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
\echo 'Test database provisioned. Set EIF_TEST_DATABASE_URL privately to this database and run test_xml_analytics_postgres.py.'
\echo 'The integration test creates unique schemas and rolls back its objects.'
