"""Explicit, transactional reset of one dedicated EIF PostgreSQL schema."""
import argparse
import json
import os
import re

import psycopg
from psycopg import sql

from backend.depo_platform.database_setup import verify_schema
from backend.depo_platform.postgres_schema import connect_timeout_seconds, statement_options
from backend.postgres_migrations import apply_migrations


def reset_schema(connection, schema, *, execute=False, confirm_target=None):
    if (not re.fullmatch('[a-z_][a-z0-9_]{0,62}', schema)
            or schema in {'public', 'information_schema'} or schema.startswith('pg_')):
        raise ValueError('Choose a dedicated, lowercase application schema')
    with connection.transaction(), connection.cursor() as cursor:
        if not execute:
            cursor.execute('SET TRANSACTION READ ONLY')
        cursor.execute('SELECT current_database(), current_user')
        database, role = cursor.fetchone()
        cursor.execute(
            """
            SELECT has_database_privilege(current_database(), 'CREATE'),
                   COALESCE((SELECT pg_has_role(nspowner, 'USAGE') FROM pg_namespace WHERE nspname=%s), true)
            """,
            (schema,),
        )
        can_create, owns_schema = cursor.fetchone()
        blockers = []
        if not can_create:
            blockers.append('The reset role requires CREATE on the target database to recreate the schema.')
        if not owns_schema:
            blockers.append('The reset role must own the schema or inherit the owning role.')
        target = f'{database}/{schema}'
        cursor.execute(
            """SELECT c.relname FROM pg_catalog.pg_class c
               JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
               WHERE n.nspname=%s AND c.relkind IN ('r','p','v','m','f','S')
               ORDER BY c.relname""",
            (schema,),
        )
        relations = [row[0] for row in cursor.fetchall()]
        if not execute:
            return {'status': 'preview', 'target': target, 'role': role,
                    'relations': relations, 'drop_behavior': 'CASCADE',
                    'can_execute': not blockers, 'blockers': blockers}
        if confirm_target != target:
            raise ValueError('Confirmation does not match the exact database/schema in the preview')
        if blockers:
            raise ValueError(' '.join(blockers))
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (schema + ':depo-migrations',))
        cursor.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(schema)))
        cursor.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        cursor.execute(sql.SQL('SET LOCAL search_path TO {}').format(sql.Identifier(schema)))
        apply_migrations(connection)
        from backend.depo_platform.credentials import bootstrap_environment
        bootstrap_environment(connection)
        result = verify_schema(connection)
        return {**result, 'status': 'recreated', 'target': target}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--schema', required=True)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--confirm-target')
    options = parser.parse_args()
    url = os.getenv('DEPO_DATABASE_URL') or os.getenv('DATABASE_URL')
    if not url:
        parser.error('DEPO_DATABASE_URL is required')
    os.environ['DEPO_DATABASE_SCHEMA'] = options.schema
    try:
        with psycopg.connect(url, autocommit=True, connect_timeout=connect_timeout_seconds(),
                             options=statement_options(migration=True),
                             application_name='eif-schema-reset') as connection:
            result = reset_schema(connection, options.schema, execute=options.execute,
                                  confirm_target=options.confirm_target)
        print(json.dumps(result))
    except (ValueError, RuntimeError, psycopg.Error) as exc:
        message = str(exc) if not isinstance(exc, psycopg.Error) else f'PostgreSQL error {exc.sqlstate or "without SQLSTATE"}'
        parser.exit(1, f'EIF schema operation failed: {message}\n')


if __name__ == '__main__':
    main()
