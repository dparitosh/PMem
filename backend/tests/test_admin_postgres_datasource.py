"""The Admin data-source registry must list PostgreSQL next to Neo4j, without secrets."""
import unittest
from unittest.mock import patch

from backend.routes import admin_routes


def fake_lookup(values):
    def lookup(*keys):
        for key in keys:
            if key in values:
                return values[key], '.env.local'
        return '', ''
    return lookup


class PostgresDatasourceTests(unittest.TestCase):
    def test_configured_database_is_listed_without_password(self):
        values = {'EIF_DATABASE_URL': 'postgresql://eif_app:s3cret@10.0.2.22:5432/eif?sslmode=disable',
                  'EIF_DATABASE_SCHEMA': 'eif_v2'}
        with patch.object(admin_routes, '_env_lookup', side_effect=fake_lookup(values)):
            row = admin_routes._postgres_datasource()
        self.assertEqual(row['id'], 'postgresql')
        self.assertEqual(row['status'], 'configured')
        self.assertEqual(row['database'], 'eif')
        self.assertEqual(row['schema'], 'eif_v2')
        self.assertEqual(row['deployment_type'], 'remote')
        self.assertNotIn('s3cret', repr(row))
        self.assertNotIn('eif_app', repr(row))

    def test_missing_url_is_reported_not_hidden(self):
        with patch.object(admin_routes, '_env_lookup', side_effect=fake_lookup({})):
            row = admin_routes._postgres_datasource()
        self.assertEqual(row['status'], 'not_configured')
        self.assertEqual(row['schema'], 'eif')

    def test_registry_lists_neo4j_and_postgresql(self):
        import inspect
        source = inspect.getsource(admin_routes)
        self.assertIn('_postgres_datasource()', source)
        self.assertIn('neo4j,\n            _postgres_datasource(),', source)


if __name__ == '__main__':
    unittest.main()
