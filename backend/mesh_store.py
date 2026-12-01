"""PostgreSQL-backed control-plane registry; no SQLite runtime dependency."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
from typing import Any

from backend.depo_platform.execution_guard import ensure_execution_allowed
from backend.depo_platform.postgres_schema import connect_timeout_seconds, select_schema, statement_options


class PostgresRegistry:
    def __init__(self, namespace: str) -> None:
        self.namespace = namespace

    @property
    def database_url(self) -> str:
        value = os.getenv("DEPO_DATABASE_URL") or os.getenv("DATABASE_URL")
        if not value:
            raise RuntimeError("DEPO_DATABASE_URL (or DATABASE_URL) must configure PostgreSQL persistence")
        return value

    @contextmanager
    def _connect(self):
        from backend.depo_platform.postgres_pool import connection as pooled_connection
        with pooled_connection(
            self.database_url,
            autocommit=True,
            connect_timeout=connect_timeout_seconds(),
            application_name="depo-control-plane",
            options=statement_options(),
        ) as connection:
            with connection.cursor() as cursor:
                select_schema(cursor)
            yield connection

    @contextmanager
    def _session_connect(self, *, bounded=False):
        """Dedicated sessions for advisory locks; never return locks to a pool."""
        import psycopg
        from backend.depo_platform.operations import current_operation
        operation = current_operation() if bounded else None
        connect_timeout = connect_timeout_seconds()
        if operation:
            import math
            remaining = operation.timeout(connect_timeout)
            if remaining < 2:
                raise TimeoutError('Insufficient operation budget to open a PostgreSQL lock session')
            connect_timeout = max(2, math.floor(remaining))
        with psycopg.connect(self.database_url, autocommit=True, connect_timeout=connect_timeout,
                application_name='depo-control-plane-lock', options=statement_options()) as connection:
            from backend.depo_platform.postgres_pool import _DeadlineConnection
            selected = _DeadlineConnection(connection) if operation else connection
            with selected.cursor() as cursor: select_schema(cursor)
            yield selected

    def all(self) -> dict[str, Any]:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute("SELECT key, value FROM eif_registry WHERE namespace = %s", (self.namespace,))
            return {key: value for key, value in cursor.fetchall()}

    def prefix_items(self, prefix: str, *, limit: int = 1000) -> dict[str, Any]:
        """Read bounded configuration keys without loading unrelated version/audit records."""
        if not isinstance(prefix, str) or not prefix or type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError('Invalid registry prefix lookup')
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute("SELECT key, value FROM eif_registry WHERE namespace=%s AND left(key, length(%s))=%s ORDER BY key LIMIT %s",
                           (self.namespace, prefix, prefix, limit))
            return dict(cursor.fetchall())

    def prefix_latest(self, prefix: str, *, limit: int = 100) -> list[tuple[str, dict[str, Any]]]:
        """Newest-first bounded read for time-ordered keys (keys embed a sortable timestamp)."""
        if not isinstance(prefix, str) or not prefix or type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError('Invalid registry prefix lookup')
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute("SELECT key, value FROM eif_registry WHERE namespace=%s AND left(key, length(%s))=%s ORDER BY key DESC LIMIT %s",
                           (self.namespace, prefix, prefix, limit))
            return [(key, value) for key, value in cursor.fetchall()]

    def delete_prefix(self, prefix: str) -> int:
        """Delete every record whose key starts with a non-empty prefix."""
        if not isinstance(prefix, str) or not prefix:
            raise ValueError('Invalid registry delete prefix')
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute("DELETE FROM eif_registry WHERE namespace=%s AND left(key, length(%s))=%s",
                           (self.namespace, prefix, prefix))
            return cursor.rowcount

    def keys_expired_before(self, *, scope: str, field: str, cutoff: str, limit: int = 500) -> list[str]:
        """Bounded keys of one scope whose timestamp is older than the cut-off and that are not on legal hold."""
        if field not in {'created_at', 'updated_at'} or not scope or not cutoff or not 1 <= limit <= 1000:
            raise ValueError('Invalid registry retention lookup')
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"SELECT key FROM eif_registry WHERE namespace=%s AND value->>'scope'=%s AND value->>'{field}' < %s "
                           "AND COALESCE((value->>'legal_hold')::boolean, false) = false ORDER BY key LIMIT %s",
                           (self.namespace, scope, cutoff, limit))
            return [row[0] for row in cursor.fetchall()]

    def find_by_field(self, field: str, value: str, *, limit: int = 2, after_key: str = '') -> list[dict[str, Any]]:
        """Bounded identity lookup without counting an entire namespace."""
        if not 1 <= limit <= 100:
            raise ValueError('Invalid registry lookup limit')
        with self._connect() as connection, connection.cursor() as cursor:
            if after_key:
                cursor.execute('SELECT value FROM eif_registry WHERE namespace=%s AND value->>%s=%s AND key>%s ORDER BY key LIMIT %s',
                               (self.namespace, field, value, after_key, limit))
            elif field == 'source':
                cursor.execute("SELECT value FROM eif_registry WHERE namespace=%s AND value->>'source'=%s ORDER BY key LIMIT %s",
                               (self.namespace, value, limit))
            else:
                cursor.execute('SELECT value FROM eif_registry WHERE namespace=%s AND value->>%s=%s ORDER BY key LIMIT %s',
                               (self.namespace, field, value, limit))
            return [row[0] for row in cursor.fetchall()]

    def product_versions(self, product_id):
        with self._connect() as db, db.cursor() as cursor:
            cursor.execute("SELECT key, value FROM eif_registry WHERE namespace=%s AND value->>'product_id'=%s", (self.namespace, product_id))
            return dict(cursor.fetchall())

    def get(self, key: str) -> dict[str, Any] | None:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute("SELECT value FROM eif_registry WHERE namespace = %s AND key = %s", (self.namespace, key))
            row = cursor.fetchone()
            return row[0] if row else None

    def page(self, *, limit=100, offset=0, field=None, value=None, exclude_latest=False, order_field=None, exclude_superseded=False, projection=None):
        """Bounded, deterministic database pagination over JSON registry records."""
        if offset < 0 or not 1 <= limit <= 1000:
            raise ValueError('Invalid registry page')
        selection, selection_args = 'value', []
        if projection is not None:
            if not isinstance(projection, dict) or not 1 <= len(projection) <= 96 or any(
                not isinstance(name, str) or not isinstance(path, list) or not path or
                any(not isinstance(part, str) for part in path) for name, path in projection.items()
            ):
                raise ValueError('Invalid registry projection')
            # PostgreSQL limits function arguments to 100. Each projected field
            # uses two, so build bounded objects before combining them.
            entries = list(projection.items())
            selection = '(' + ' || '.join(
                'jsonb_build_object(' + ','.join('%s::text, value #> %s::text[]' for _ in entries[start:start+32]) + ')'
                for start in range(0, len(entries), 32)
            ) + ')'
            selection_args = [item for name, path in projection.items() for item in (name, path)]
        where = 'namespace=%s'
        args = [self.namespace]
        if field is not None:
            if field == 'status':
                where += " AND value->>'status'=%s"
                args.append(value)
            else:
                where += ' AND value->>%s=%s'
                args.extend([field, value])
        if exclude_latest:
            where += " AND right(key,7) <> ':latest'"
        if exclude_superseded:
            where += " AND COALESCE(value->>'status','') <> 'superseded'"
        with self._connect() as db, db.transaction(), db.cursor() as cursor:
            cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
            cursor.execute('SELECT count(*) FROM eif_registry WHERE '+where, args)
            total = cursor.fetchone()[0]
            ordering = 'updated_at DESC, key' if order_field is None else "COALESCE(value->>%s,'') DESC, key DESC"
            order_args = [] if order_field is None else [order_field]
            cursor.execute('SELECT '+selection+' FROM eif_registry WHERE '+where+' ORDER BY '+ordering+' LIMIT %s OFFSET %s', [*selection_args,*args,*order_args,limit,offset])
            return total, [row[0] for row in cursor.fetchall()]

    def transition_bundle(self, key, value, *, related_store, expected_rows, updated_rows, expected_value):
        """CAS related registry rows (including absent revisions) and a receipt."""
        ensure_execution_allowed()
        if set(expected_rows)!=set(updated_rows) or not 1<=len(expected_rows)<=500:
            raise ValueError('Invalid related transition set')
        class ConcurrentInsert(Exception):
            pass
        try:
            with self._connect() as db, db.transaction(), db.cursor() as cursor:
                cursor.execute('SELECT value FROM eif_registry WHERE namespace=%s AND key=%s FOR UPDATE',(self.namespace,key))
                current=cursor.fetchone()
                if not current or current[0]!=expected_value:return False
                cursor.execute('SELECT key,value FROM eif_registry WHERE namespace=%s AND key=ANY(%s) ORDER BY key FOR UPDATE',
                               (related_store.namespace,sorted(expected_rows)))
                if dict(cursor.fetchall())!={row:expected for row,expected in expected_rows.items() if expected is not None}:return False
                # Unique insertion detects a competing new revision even if it
                # was absent from the SELECT snapshot. Throw to roll back all
                # inserts/updates together; never commit a partial bundle.
                for row in sorted(expected_rows):
                    if expected_rows[row] is None:
                        cursor.execute('INSERT INTO eif_registry(namespace,key,value) VALUES(%s,%s,%s::jsonb) ON CONFLICT(namespace,key) DO NOTHING RETURNING key',
                                       (related_store.namespace,row,json.dumps(updated_rows[row])))
                        if cursor.fetchone() is None:raise ConcurrentInsert()
                existing=[row for row in sorted(updated_rows) if expected_rows[row] is not None]
                if existing:
                    cursor.executemany('UPDATE eif_registry SET value=%s::jsonb,updated_at=now() WHERE namespace=%s AND key=%s',
                        [(json.dumps(updated_rows[row]),related_store.namespace,row) for row in existing])
                cursor.execute('INSERT INTO eif_registry(namespace,key,value) VALUES(%s,%s,%s::jsonb) ON CONFLICT(namespace,key) DO UPDATE SET value=excluded.value,updated_at=now()',
                               (self.namespace,key,json.dumps(value)))
            return True
        except ConcurrentInsert:
            return False

    def put_with_related(self, key, value, *, related_namespace, related_key, related_value):
        """Commit a product and its approval evidence as one database unit."""
        ensure_execution_allowed()
        with self._connect() as db, db.transaction(), db.cursor() as cursor:
            cursor.executemany('INSERT INTO eif_registry(namespace,key,value) VALUES (%s,%s,%s::jsonb) ON CONFLICT(namespace,key) DO UPDATE SET value=excluded.value,updated_at=now()',
                [(self.namespace,key,json.dumps(value)),(related_namespace,related_key,json.dumps(related_value))])
        return value

    def recent(self, limit: int = 100) -> list[dict[str, Any]]:
        """Return bounded newest values without loading the registry namespace."""
        bounded = max(1, min(int(limit), 1000))
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT value FROM eif_registry WHERE namespace = %s ORDER BY updated_at DESC, key LIMIT %s",
                (self.namespace, bounded),
            )
            return [row[0] for row in cursor.fetchall()]

    def prune_completed(self, retention_days: int) -> int:
        """Expire completed records in this namespace, using database timestamps."""
        if type(retention_days) is not int or not 1 <= retention_days <= 3650:
            raise ValueError('Retention must be between 1 and 3650 days')
        ensure_execution_allowed()
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute("DELETE FROM eif_registry WHERE namespace=%s AND value->>'status'='completed' AND coalesce(value->>'legal_hold', 'false')='false' AND updated_at < now() - %s * interval '1 day'",
                           (self.namespace, retention_days))
            return cursor.rowcount

    def latest_job_run(self, job_id: str, version: str) -> dict[str, Any] | None:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute("SELECT value FROM eif_registry WHERE namespace=%s AND value->>'job_id'=%s AND value->>'job_version'=%s ORDER BY (value->>'started_at')::timestamptz DESC, key DESC LIMIT 1", (self.namespace, job_id, version))
            row = cursor.fetchone()
            return row[0] if row else None

    def page_keys(self, offset: int, limit: int) -> tuple[int, list[str]]:
        """Page identifiers without loading every manifest into process memory."""
        if offset < 0 or not 1 <= limit <= 200:
            raise ValueError("Invalid registry page")
        with self._connect() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
            cursor.execute("SELECT count(*) FROM eif_registry WHERE namespace = %s AND right(key, 7) <> ':latest'", (self.namespace,))
            total = cursor.fetchone()[0]
            cursor.execute("SELECT key FROM eif_registry WHERE namespace = %s AND right(key, 7) <> ':latest' ORDER BY key LIMIT %s OFFSET %s", (self.namespace, limit, offset))
            return total, [row[0] for row in cursor.fetchall()]


    def execution_candidates(self, limit: int, stale_before: str, heartbeat_namespace: str) -> list[dict[str, Any]]:
        """Bounded pending work; exclude active executors and uncertain writes."""
        if not 1 <= limit <= 100: raise ValueError('Execution candidate limit must be between 1 and 100')
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute("""
                SELECT r.value FROM eif_registry r
                LEFT JOIN eif_registry h ON h.namespace=%s AND h.key=r.key || ':' || COALESCE(r.value->>'execution_id','')
                WHERE r.namespace=%s AND r.value->>'execution_mode'='worker'
                  AND (r.value->>'authorization_retry_at' IS NULL
                       OR (r.value->>'authorization_retry_at')::timestamptz <= now()
                       OR (r.value->>'deadline_at')::timestamptz <= now())
                  AND COALESCE(r.value->'pending_step'->>'mutates','false') <> 'true'
                  AND COALESCE(r.value->>'reconciliation_required','false') <> 'true'
                  AND COALESCE(r.value->'compensations', '{}'::jsonb) IN ('{}'::jsonb, 'null'::jsonb)
                  AND (r.value->>'status' IN ('queued','interrupted') OR
                       (r.value->>'status'='running' AND GREATEST(r.updated_at,COALESCE(h.updated_at,r.updated_at)) <= %s::timestamptz))
                ORDER BY r.updated_at ASC, r.key ASC LIMIT %s
            """, (heartbeat_namespace,self.namespace,stale_before,limit))
            return [row[0] for row in cursor.fetchall()]

    def create(self, key: str, value: dict[str, Any]) -> dict[str, Any]:
        """Insert an immutable record atomically; never overwrite a conflict."""
        ensure_execution_allowed()
        if not isinstance(value, dict):
            raise ValueError("Registry values must be JSON objects")
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute("INSERT INTO eif_registry(namespace, key, value) VALUES (%s, %s, %s::jsonb) ON CONFLICT(namespace, key) DO NOTHING RETURNING value", (self.namespace, key, json.dumps(value)))
            row = cursor.fetchone()
            if row is None:
                raise FileExistsError("A record with this identity already exists")
            return row[0]

    def put(self, key: str, value: dict[str, Any]) -> dict[str, Any]:
        return self.put_many({key: value})[key]

    def put_many(self, values: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        ensure_execution_allowed()
        if any(not isinstance(value, dict) for value in values.values()):
            raise ValueError("Registry values must be JSON objects")
        if not values:
            return values
        # _connect() uses autocommit for single-statement operations. A bulk
        # write must commit or roll back as one unit if any item is invalid.
        with self._connect() as connection, connection.transaction(), connection.cursor() as cursor:
            # One server statement per bounded batch preserves deadline checks
            # without a network round trip for each individual registry row.
            rows = list(values.items())
            for offset in range(0, len(rows), 100):
                cursor.execute("INSERT INTO eif_registry(namespace, key, value) SELECT %s, entry.key, entry.value FROM jsonb_each(%s::jsonb) AS entry ON CONFLICT(namespace, key) DO UPDATE SET value=excluded.value, updated_at=now()",
                               (self.namespace, json.dumps(dict(rows[offset:offset + 100]))))
        return values

    def due_pending(self, limit: int = 100) -> list[tuple[str, dict[str, Any]]]:
        bounded = max(1, min(int(limit), 1000))
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute("SELECT key, value FROM eif_registry WHERE namespace=%s AND value->>'status'='pending_catalog_registration' AND (value->>'next_catalog_attempt_at' IS NULL OR (value->>'next_catalog_attempt_at')::timestamptz <= now()) ORDER BY updated_at, key LIMIT %s", (self.namespace, bounded))
            return cursor.fetchall()

    def compare_and_put(self, key: str, expected: dict[str, Any], value: dict[str, Any]) -> bool:
        ensure_execution_allowed()
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute("UPDATE eif_registry SET value=%s::jsonb, updated_at=now() WHERE namespace=%s AND key=%s AND value=%s::jsonb RETURNING key", (json.dumps(value), self.namespace, key, json.dumps(expected)))
            return cursor.fetchone() is not None

    def claim_next(self, *, worker_id: str, lease_seconds: int = 300) -> dict[str, Any] | None:
        """Atomically claim one data-job registry value using SKIP LOCKED."""
        if self.namespace != "data_job_runs":
            raise RuntimeError("claim_next is only valid for the data-job run registry")
        now = datetime.now(timezone.utc)
        expires = now + timedelta(seconds=max(30, min(int(lease_seconds), 3600)))
        lease = json.dumps({"claimed_at": now.isoformat(), "heartbeat_at": now.isoformat(), "expires_at": expires.isoformat()})
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                WITH candidate AS (
                  SELECT key FROM eif_registry
                  WHERE namespace = CAST(%s AS text) AND (
                    value->>'status' = 'queued' OR
                    (value->>'status' = 'running' AND NULLIF(value->>'worker_id','') IS NOT NULL
                      AND NULLIF(value->'lease'->>'expires_at','') IS NOT NULL
                      AND (value->'lease'->>'expires_at')::timestamptz <= CAST(%s AS timestamptz))
                  ) AND (NULLIF(value->>'available_at','') IS NULL OR NULLIF(value->>'available_at','')::timestamptz <= CAST(%s AS timestamptz))
                  ORDER BY updated_at, key FOR UPDATE SKIP LOCKED LIMIT 1
                )
                UPDATE eif_registry AS r SET
                  value = r.value || jsonb_build_object(
                    'status','running','worker_id',CAST(%s AS text),'attempt',COALESCE((r.value->>'attempt')::int,0)+1,
                    'lease',CAST(%s AS jsonb)
                  ), updated_at = now()
                FROM candidate WHERE r.namespace = CAST(%s AS text) AND r.key = candidate.key
                RETURNING r.value
                """,
                (self.namespace, now.isoformat(), now.isoformat(), worker_id, lease, self.namespace),
            )
            row = cursor.fetchone()
            return row[0] if row else None

    def transition_owned(self, key: str, expected: dict[str, Any], value: dict[str, Any]) -> dict[str, Any]:
        """Fence writes from workers whose claim has already been replaced."""
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """UPDATE eif_registry SET value=%s::jsonb, updated_at=now()
                   WHERE namespace=%s AND key=%s AND value->>'status'='running'
                     AND value->>'worker_id'=%s
                     AND COALESCE((value->>'attempt')::int,0)=%s
                     AND (value->'lease'->>'expires_at')::timestamptz > now()
                   RETURNING value""",
                (json.dumps(value), self.namespace, key, expected.get("worker_id"), int(expected.get("attempt") or 0)),
            )
            row = cursor.fetchone()
            if not row:
                raise ValueError("Worker no longer owns this run lease")
            return row[0]

    def heartbeat(self, *, key: str, worker_id: str, attempt: int, lease: dict[str, Any]) -> dict[str, Any] | None:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """UPDATE eif_registry SET value=jsonb_set(value,'{lease}',%s::jsonb), updated_at=now()
                   WHERE namespace=%s AND key=%s AND value->>'status'='running' AND value->>'worker_id'=%s
                     AND COALESCE((value->>'attempt')::int,0)=%s
                     AND (value->'lease'->>'expires_at')::timestamptz > now()
                   RETURNING value""",
                (json.dumps(lease), self.namespace, key, worker_id, attempt),
            )
            row = cursor.fetchone()
            return row[0] if row else None

    @contextmanager
    def advisory_lock(self, key: str, *, bounded=False):
        """Hold a PostgreSQL session lock for one cross-process operation."""
        lock_name = f"{self.namespace}:{key}"
        with self._session_connect(bounded=bounded) as connection, connection.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(hashtextextended(%s, 0))", (lock_name,))
            acquired = bool(cursor.fetchone()[0])
            try:
                yield acquired
            finally:
                # Dedicated connection close releases bounded session locks;
                # no unlock SQL may run after the operation deadline.
                if acquired and not bounded:
                    cursor.execute("SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (lock_name,))


class InMemoryRegistry:
    """Test double only; never selected by service configuration."""
    def __init__(self, namespace: str = "test") -> None:
        self.namespace = namespace
        self.values: dict[str, dict[str, Any]] = {}
    def all(self) -> dict[str, Any]: return dict(self.values)
    def prefix_items(self, prefix: str, *, limit: int = 1000) -> dict[str, Any]:
        return dict(sorted((key,value) for key,value in self.values.items() if key.startswith(prefix))[:limit])
    def get(self, key: str) -> dict[str, Any] | None: return self.values.get(key)
    def product_versions(self, product_id: str) -> dict[str, Any]:
        """Same contract as PostgresRegistry.product_versions: every record of one product, by key."""
        return {key: value for key, value in self.values.items() if isinstance(value, dict) and value.get('product_id') == product_id}
    def find_by_field(self, field: str, value: str, *, limit: int = 2, after_key: str = '') -> list[dict[str, Any]]:
        if not 1 <= limit <= 100:
            raise ValueError('Invalid registry lookup limit')
        return [record for key, record in sorted(self.values.items()) if key > after_key and record.get(field) == value][:limit]
    def page(self, *, limit=100, offset=0, field=None, value=None, exclude_latest=False, order_field=None):
        if offset < 0 or not 1 <= limit <= 1000:
            raise ValueError('Invalid registry page')
        rows = [(key, item) for key, item in self.values.items()
            if (not exclude_latest or not key.endswith(':latest')) and (field is None or item.get(field) == value)]
        rows.sort(key=lambda pair: (str(pair[1].get(order_field) or '') if order_field else '', pair[0]), reverse=True)
        return len(rows), [item for _, item in rows[offset:offset+limit]]
    def latest_job_run(self, job_id, version):
        matches = [v for v in self.values.values() if v.get('job_id') == job_id and v.get('job_version') == version]
        return max(matches, key=lambda v: v.get('started_at', ''), default=None)
    def recent(self, limit: int = 100) -> list[dict[str, Any]]: return list(reversed(list(self.values.values())))[:limit]
    def create(self, key: str, value: dict[str, Any]) -> dict[str, Any]:
        if key in self.values: raise FileExistsError("A record with this identity already exists")
        if not isinstance(value, dict): raise ValueError("Registry values must be JSON objects")
        self.values[key] = value
        return value
    def put(self, key: str, value: dict[str, Any]) -> dict[str, Any]: self.values[key] = value; return value
    def put_many(self, values: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]: self.values.update(values); return values
    def due_pending(self, limit=100):
        current = datetime.now(timezone.utc)
        return [(k,v) for k,v in self.values.items() if v.get('status') == 'pending_catalog_registration' and (not v.get('next_catalog_attempt_at') or datetime.fromisoformat(v['next_catalog_attempt_at']) <= current)][:max(1,min(int(limit),1000))]
    def transition_bundle(self, key, value, *, related_store, expected_rows, updated_rows, expected_value):
        if self.get(key)!=expected_value or {row:related_store.get(row) for row in expected_rows}!=expected_rows:return False
        related_store.values.update(updated_rows)
        self.values[key]=value
        return True
    def compare_and_put(self, key, expected, value):
        if self.values.get(key) != expected: return False
        self.values[key] = value
        return True
    def heartbeat(self, *, key: str, worker_id: str, attempt: int, lease: dict[str, Any]) -> dict[str, Any] | None:
        value = self.values.get(key)
        if not value or value.get("status") != "running" or value.get("worker_id") != worker_id or value.get("attempt") != attempt: return None
        if datetime.fromisoformat(value["lease"]["expires_at"]) <= datetime.now(timezone.utc): return None
        return self.put(key, {**value, "lease": lease})
    @contextmanager
    def advisory_lock(self, key: str):
        yield True
