"""Upgrade ordering and immutable-history safeguards without a live database."""
import unittest
import os
from unittest.mock import MagicMock, patch

from backend import postgres_migrations as migrations


class UpgradeHistoryTests(unittest.TestCase):
    def run_upgrade(self, history):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = history
        migrations.apply_migrations(connection)
        return cursor

    def test_existing_prefix_applies_only_pending_sql(self):
        first = migrations.MIGRATIONS[0]
        cursor = self.run_upgrade([(first[0], first[1], migrations.migration_checksum(first[2]))])
        executed = [call.args[0] for call in cursor.execute.call_args_list]
        for statement in first[2]:
            self.assertNotIn(statement, executed)
        for _, _, statements in migrations.MIGRATIONS[1:]:
            for statement in statements:
                self.assertIn(statement, executed)

    def test_complete_history_is_idempotent(self):
        cursor = self.run_upgrade([(v, n, migrations.migration_checksum(s)) for v, n, s in migrations.MIGRATIONS])
        self.assertFalse(any(call.args[0].startswith('INSERT INTO eif_schema_migrations') for call in cursor.execute.call_args_list))

    def test_customer_version_eleven_applies_additive_analytics_migrations(self):
        history = [(v, n, migrations.migration_checksum(s)) for v, n, s in migrations.MIGRATIONS if v <= 11]
        cursor = self.run_upgrade(history)
        pending = [(v, n, s) for v, n, s in migrations.MIGRATIONS if v > 11]
        self.assertEqual([(v, n) for v, n, _ in pending], [(12, 'ontology_catalog_pagination'), (13, 'registry_workflow_lookup'), (14, 'analytics_discovery'), (15, 'semantic_datasets'), (16, 'business_marts'), (17, 'speed_event_pagination'), (18, 'trs_reporting_replica'), (19, 'project_approval_roles'), (20, 'project_approval_keys'), (21, 'analytics_profile_dimensions'), (22, 'analytics_history')])
        sql = pending[0][2][0]
        self.assertIn('CREATE INDEX idx_eif_ontology_catalog_created', sql)
        self.assertIn(sql, [call.args[0] for call in cursor.execute.call_args_list])
        for _,_,statements in pending:
            for statement in statements:
                for destructive in ('DROP TABLE','DELETE FROM','TRUNCATE','ALTER TABLE'):
                    self.assertNotIn(destructive,statement.upper())

    def test_every_previous_release_prefix_applies_only_pending_migrations(self):
        for count in range(len(migrations.MIGRATIONS) + 1):
            with self.subTest(applied_count=count):
                history = [(v, n, migrations.migration_checksum(s)) for v, n, s in migrations.MIGRATIONS[:count]]
                cursor = self.run_upgrade(history)
                executed = [call.args[0] for call in cursor.execute.call_args_list]
                for index, (_, _, statements) in enumerate(migrations.MIGRATIONS):
                    for statement in statements:
                        self.assertEqual(statement in executed, index >= count)

    def test_legacy_checksum_requires_explicit_review(self):
        v, n, _ = migrations.MIGRATIONS[0]
        with patch.dict(os.environ, {'EIF_ACCEPT_LEGACY_MIGRATION_CHECKSUMS': 'false'}):
            with self.assertRaisesRegex(RuntimeError, 'Legacy migration checksums'):
                self.run_upgrade([(v, n, None)])

    def test_reviewed_legacy_checksum_is_recorded_without_replaying_sql(self):
        v, n, statements = migrations.MIGRATIONS[0]
        with patch.dict(os.environ, {'EIF_ACCEPT_LEGACY_MIGRATION_CHECKSUMS': 'true'}):
            cursor = self.run_upgrade([(v, n, None)])
        executed = [call.args[0] for call in cursor.execute.call_args_list]
        for statement in statements:
            self.assertNotIn(statement, executed)
        self.assertIn('UPDATE eif_schema_migrations SET checksum=%s WHERE version=%s', executed)

    def test_missing_earlier_version_is_rejected(self):
        v, n, s = migrations.MIGRATIONS[1]
        with self.assertRaisesRegex(RuntimeError, 'missing earlier versions'):
            self.run_upgrade([(v, n, migrations.migration_checksum(s))])

    def test_changed_sql_is_rejected(self):
        v, n, _ = migrations.MIGRATIONS[0]
        with self.assertRaisesRegex(RuntimeError, 'checksum differs'):
            self.run_upgrade([(v, n, 'changed')])

    def test_newer_release_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, 'newer than or unknown'):
            self.run_upgrade([(999, 'future', 'checksum')])

    def _run_with_regclass_probe(self, existing_table):
        """Simulate to_regclass: return the table name only for the probed table."""
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        state = {}

        def execute(sql, *args):
            state['sql'] = sql

        def fetchone():
            sql = state.get('sql', '')
            if 'to_regclass' in sql and existing_table and existing_table in sql:
                return (existing_table,)
            if 'to_regclass' in sql:
                return (None,)
            return None

        cursor.execute.side_effect = execute
        cursor.fetchone.side_effect = fetchone
        cursor.fetchall.return_value = [(v, n, migrations.migration_checksum(s)) for v, n, s in migrations.MIGRATIONS]
        migrations.apply_migrations(connection)
        return cursor

    def test_probe_checks_only_the_pre_eif_legacy_table(self):
        cursor = self._run_with_regclass_probe(None)
        probes = [c.args[0] for c in cursor.execute.call_args_list if 'to_regclass' in c.args[0]]
        self.assertEqual(len(probes), 1)
        self.assertIn('depo_schema_migrations', probes[0])
        self.assertNotIn('eif_schema_migrations', probes[0])

    def test_current_eif_history_table_is_not_treated_as_legacy(self):
        # A rerun against a schema this release already migrated must proceed.
        cursor = self._run_with_regclass_probe(None)
        self.assertFalse(any(c.args[0].startswith('INSERT INTO eif_schema_migrations') for c in cursor.execute.call_args_list))

    def test_pre_eif_history_table_is_refused(self):
        with self.assertRaisesRegex(RuntimeError, 'Legacy PostgreSQL schema detected'):
            self._run_with_regclass_probe('depo_schema_migrations')


if __name__ == '__main__':
    unittest.main()
