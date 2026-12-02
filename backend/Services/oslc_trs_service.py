"""OSLC TRS with PostgreSQL ordering and an optional single-process file store."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from contextlib import contextmanager
import json
import os
from pathlib import Path
import threading
import time
import uuid
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urlparse
from backend.mesh_store import PostgresRegistry


@dataclass(frozen=True)
class TRSEvent:
    event_id: str
    order: int
    event_type: str
    resource_uri: str
    changed_at: str
    title: str
    metadata: Dict[str, Any]


class OSLCTRSService:
    _lock = threading.Lock()
    MAX_EVENTS = 5000
    LOCK_TIMEOUT_SECONDS = 10.0
    STALE_LOCK_SECONDS = 60.0
    _store = PostgresRegistry("oslc_trs")
    _state_key = "change_log"

    @classmethod
    def _storage_backend(cls) -> str:
        """Select durable PostgreSQL state unless file mode is explicit.

        A file-backed TRS cannot provide one ordered change log across multiple
        service instances. It remains available only for isolated development
        and compatibility tests where PostgreSQL is intentionally absent.
        """
        backend = str(os.getenv("OSLC_TRS_STORE", "postgres")).strip().lower()
        if backend not in {"postgres", "file"}:
            raise RuntimeError("OSLC_TRS_STORE must be postgres or file")
        return backend

    @classmethod
    def is_enabled(cls) -> bool:
        return str(os.getenv('OSLC_TRS_ENABLED', os.getenv('OSLC_ENABLED', 'true'))).strip().lower() in {'true', '1', 'yes'}

    @classmethod
    def base_url(cls) -> str:
        configured = str(os.getenv('OSLC_BASE_URL', '')).strip().rstrip('/')
        if configured:
            return configured
        host = str(os.getenv('APP_HOST', '')).strip() or 'localhost'
        port = str(os.getenv('APP_PORT', os.getenv('BACKEND_PORT', '8000'))).strip() or '8000'
        scheme = str(os.getenv('APP_SCHEME', 'http')).strip() or 'http'
        return f'{scheme}://{host}:{port}'

    @classmethod
    def _storage_path(cls) -> Path:
        root = Path(__file__).resolve().parents[2]
        target = root / 'uploads' / 'oslc_trs' / 'change_log.json'
        target.parent.mkdir(parents=True, exist_ok=True)
        return target

    @classmethod
    def _load(cls) -> Dict[str, Any]:
        if cls._storage_backend() == "postgres":
            try:
                state = cls._store.get(cls._state_key)
                if state is None:
                    initial={"events":[],"counter":0,"first_retained_order":0,"stream_id":str(uuid.uuid4())}
                    try:state=cls._store.create(cls._state_key,initial)
                    except FileExistsError:state=cls._store.get(cls._state_key)
                if isinstance(state,dict) and not state.get('stream_id'):
                    updated={**state,'stream_id':str(uuid.uuid4())}
                    if cls._store.compare_and_put(cls._state_key,state,updated):state=updated
                    else:state=cls._store.get(cls._state_key)
            except RuntimeError as exc:
                raise RuntimeError("OSLC TRS PostgreSQL state is unavailable") from exc
            if not isinstance(state, dict) or not isinstance(state.get("events", []), list):
                raise RuntimeError("OSLC TRS PostgreSQL state has an invalid structure")
            if not isinstance(state.get("stream_id"),str) or not state["stream_id"]:raise RuntimeError("OSLC TRS stream identity is invalid")
            events = state.get("events") or []
            orders = [int(event.get("order") or 0) for event in events if isinstance(event, dict)]
            counter = int(state.get("counter") or 0)
            if orders and counter < max(orders):
                raise RuntimeError("OSLC TRS PostgreSQL counter is behind its retained events")
            state["counter"] = counter
            state["first_retained_order"] = int(state.get("first_retained_order") or (min(orders) if orders else 0))
            return state
        path = cls._storage_path()
        if not path.exists():
            return {'events': [], 'counter': 0, 'first_retained_order': 0,'stream_id':'uninitialized'}
        try:
            state = json.loads(path.read_text(encoding='utf-8'))
        except Exception as exc:
            raise RuntimeError(f'OSLC TRS changelog is unreadable: {path}: {exc}') from exc
        if not isinstance(state, dict) or not isinstance(state.get('events', []), list):
            raise RuntimeError(f'OSLC TRS changelog has an invalid structure: {path}')
        events = state.get('events') or []
        orders = [int(event.get('order') or 0) for event in events if isinstance(event, dict)]
        counter = int(state.get('counter') or 0)
        if orders and counter < max(orders):
            raise RuntimeError(f'OSLC TRS counter is behind its retained events: {path}')
        state.setdefault('stream_id','legacy')
        state['counter'] = counter
        state['first_retained_order'] = int(state.get('first_retained_order') or (min(orders) if orders else 0))
        return state

    @classmethod
    def _save(cls, payload: Dict[str, Any]) -> None:
        if payload.get('stream_id') in {None,'legacy','uninitialized'}:payload={**payload,'stream_id':str(uuid.uuid4())}
        if cls._storage_backend() == "postgres":
            try:
                cls._store.put(cls._state_key, payload)
                return
            except RuntimeError as exc:
                raise RuntimeError("OSLC TRS PostgreSQL state could not be saved") from exc
        path = cls._storage_path()
        temp_path = path.with_name(f'.{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp')
        try:
            with temp_path.open('w', encoding='utf-8') as handle:
                json.dump(payload, handle, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, path)
        finally:
            if temp_path.exists():
                temp_path.unlink(missing_ok=True)

    @classmethod
    @contextmanager
    def _cross_process_lock(cls):
        if cls._storage_backend() == "postgres":
            with cls._store.advisory_lock(cls._state_key) as acquired:
                if not acquired:
                    raise RuntimeError("Could not acquire OSLC TRS PostgreSQL advisory lock")
                yield
            return
        lock_path = cls._storage_path().with_suffix('.lock')
        deadline = time.monotonic() + cls.LOCK_TIMEOUT_SECONDS
        descriptor = None
        while descriptor is None:
            try:
                descriptor = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(descriptor, f'{os.getpid()}\n'.encode('ascii', errors='ignore'))
            except FileExistsError:
                try:
                    if time.time() - lock_path.stat().st_mtime > cls.STALE_LOCK_SECONDS:
                        lock_path.unlink(missing_ok=True)
                        continue
                except FileNotFoundError:
                    continue
                if time.monotonic() >= deadline:
                    raise RuntimeError(f'Timed out acquiring OSLC TRS lock: {lock_path}')
                time.sleep(0.05)
        try:
            yield
        finally:
            if descriptor is not None:
                os.close(descriptor)
            lock_path.unlink(missing_ok=True)

    @classmethod
    def _normalize_resource_path(cls, resource_uri: str) -> str:
        raw = str(resource_uri or '').strip()
        if not raw:
            raise ValueError('OSLC TRS resource URI is required')
        parsed = urlparse(raw)
        path = parsed.path or raw
        query = f'?{parsed.query}' if parsed.query else ''
        if path.startswith('/api/v1/ontology/'):
            ontology_id = path.rsplit('/', 1)[-1]
            return f'/oslc/shapes/{quote(ontology_id, safe="")}'
        if path.startswith('/api/v1/import/status/'):
            task_id = path.rsplit('/', 1)[-1]
            where_value = cls._import_where(task_id)
            return f'/oslc/query/resources?oslc.where={where_value}'
        if path == '/api/v1/admin/schema-stats':
            return '/oslc/trs/base'
        if not path.startswith('/oslc/') and path != '/oslc':
            raise ValueError(f'TRS events must reference an OSLC resource: {raw}')
        from backend.oslc_service.identity import canonical_path
        return canonical_path(path, query)

    @classmethod
    def _external_resource_uri(cls, resource_uri: str) -> str:
        return f'{cls.base_url()}{cls._normalize_resource_path(resource_uri)}'

    @classmethod
    def ontology_resource_uri(cls, ontology_id: str) -> str:
        return f'{cls.base_url()}/oslc/shapes/{quote(str(ontology_id or "").strip(), safe="")}'

    @classmethod
    def _import_where(cls, task_id: str) -> str:
        # Escape the OSLC string literal before encoding the surrounding URL.
        # Match the JSON-string escaping used by OSLC query serialization.
        value = str(task_id or '').strip()
        return quote('import_id=' + json.dumps(value, ensure_ascii=True), safe='')

    @classmethod
    def import_resource_uri(cls, task_id: str) -> str:
        where_value = cls._import_where(task_id)
        return f'{cls.base_url()}/oslc/query/resources?oslc.where={where_value}'

    @classmethod
    def base_resource_uri(cls) -> str:
        return f'{cls.base_url()}/oslc/trs/base'

    @classmethod
    def _external_event(cls, event: Dict[str, Any]) -> Dict[str, Any]:
        payload = dict(event)
        payload['resource_uri'] = cls._external_resource_uri(str(event.get('resource_uri') or ''))
        return payload

    @classmethod
    def publish_event(cls, resource_uri: str, event_type: str, *, title: str = '', metadata: Optional[Dict[str, Any]] = None, delivery_id: str | None = None) -> Dict[str, Any]:
        if not cls.is_enabled():
            return {'status': 'disabled'}
        event_type_lookup = {value.lower(): value for value in ('Creation', 'Modification', 'Deletion')}
        normalized_event_type = event_type_lookup.get(str(event_type or '').strip().lower())
        if not normalized_event_type:
            raise ValueError(f'Unsupported OSLC TRS event type: {event_type}')
        resource_path = cls._normalize_resource_path(resource_uri)
        with cls._lock:
            with cls._cross_process_lock():
                state = cls._load()
                if delivery_id and cls._storage_backend() == 'postgres':
                    existing = cls._store.get('delivery:' + state['stream_id'] + ':' + delivery_id)
                    if existing:return cls._external_event(existing)
                state = cls._load()
                order = int(state.get('counter', 0)) + 1
                event = {
                    'event_id': str(uuid.uuid4()),
                    'order': order,
                    'event_type': normalized_event_type,
                    'resource_uri': resource_path,
                    'changed_at': datetime.now(timezone.utc).isoformat(),
                    'title': str(title or '').strip(),
                    'metadata': metadata or {},
                }
                events = list(state.get('events') or [])
                events.append(event)
                retained_events = events[-cls.MAX_EVENTS:]
                state['counter'] = order
                state['events'] = retained_events
                state['first_retained_order'] = int(retained_events[0].get('order') or order) if retained_events else 0
                if delivery_id and cls._storage_backend() == 'postgres':
                    cls._store.put_with_related(cls._state_key,state,related_namespace=cls._store.namespace,related_key='delivery:'+state['stream_id']+':'+delivery_id,related_value=event)
                else:cls._save(state)
                return cls._external_event(event)

    @classmethod
    def tracked_resource_set(cls) -> Dict[str, Any]:
        return {
            'uri': f'{cls.base_url()}/oslc/trs',
            'type': 'trs:TrackedResourceSet',
            'base': f'{cls.base_url()}/oslc/trs/base',
            'changeLog': f'{cls.base_url()}/oslc/trs/changelog',
            'domains': [
                {
                    'id': 'ap242',
                    'title': 'AP242 Product and Manufacturing Information',
                    'namespace': 'http://depo-onto.local/ap242#',
                },
                {
                    'id': 'oslc_am',
                    'title': 'OSLC Architecture Management',
                    'namespace': 'http://open-services.net/ns/am#',
                },
                {
                    'id': 'oslc_rm',
                    'title': 'OSLC Requirements Management',
                    'namespace': 'http://open-services.net/ns/rm#',
                },
            ],
        }

    @classmethod
    def base_resources(cls, limit: int = 200, snapshot_id: str | None = None, offset: int = 0) -> Dict[str, Any]:
        if snapshot_id:
            try: snapshot_id = str(uuid.UUID(snapshot_id))
            except ValueError: raise RuntimeError('Invalid TRS snapshot ID')
            if cls._storage_backend() == 'postgres':
                snapshot = cls._store.get('base:' + snapshot_id)
            else:
                path = cls._storage_path().with_name('base-' + snapshot_id + '.json')
                snapshot = json.loads(path.read_text(encoding='utf-8')) if path.exists() else None
            if not snapshot or datetime.now(timezone.utc) >= datetime.fromisoformat(snapshot['expires_at']):
                raise RuntimeError('TRS Base snapshot expired or missing; restart from /oslc/trs/base')
            return cls._base_page(snapshot_id, snapshot, offset, limit)
        if cls._storage_backend() == 'postgres':
            with cls._store._connect() as connection, connection.cursor() as cursor:
                cursor.execute("DELETE FROM eif_registry WHERE namespace = %s AND key LIKE 'base:%%' AND (value->>'expires_at')::timestamptz < now()", (cls._store.namespace,))
        else:
            for expired_path in cls._storage_path().parent.glob('base-*.json'):
                try:
                    uuid.UUID(expired_path.stem[5:])
                    value = json.loads(expired_path.read_text(encoding='utf-8'))
                    if datetime.now(timezone.utc) >= datetime.fromisoformat(value['expires_at']):
                        expired_path.unlink()
                except (ValueError, KeyError, OSError):
                    continue
        if offset: raise RuntimeError('TRS offset requires a snapshot_id')
        if cls._storage_backend() == 'postgres':
            from backend.oslc_service.trs_snapshot import build_snapshot
            return build_snapshot(cls, limit)
        state = cls._load()
        safe_limit = max(1, min(1000, int(limit or 200)))
        try:
            try:
                from backend.Services.graph_view_service import GraphViewService
                from backend.Services.oslc_service import OSLCService
            except ImportError:
                from Services.graph_view_service import GraphViewService
                from Services.oslc_service import OSLCService
            rows = GraphViewService._run(
                """
                MATCH (n)
                WHERE NOT (n:DatasheetChunk OR n:GraphChunk OR n:StagedOntologyResource OR n:OntologyPublication)
                RETURN elementId(n) AS element_id,
                       coalesce(n.uri, n.rdf_uri) AS resource_uri_identity,
                       n.ontology_id AS ontology_id,
                       coalesce(n.name, n.title, n.code, n.label, n.id, elementId(n)) AS title,
                       labels(n) AS labels,
                       {
                         element_type: n.element_type,
                         entity_type: n.entity_type,
                         type: n.type,
                         semantic_role: n.semantic_role,
                         source_format: n.source_format,
                         archimate_type: n.archimate_type
                       } AS domain_properties
                ORDER BY elementId(n)
                LIMIT $limit
                """,
                {'limit': int(os.getenv('OSLC_TRS_MAX_BASE_RESOURCES', '50000')) + 1},
            )
        except Exception as exc:
            raise RuntimeError(f'Unable to build the OSLC TRS Base from the current graph: {exc}') from exc
        maximum = int(os.getenv('OSLC_TRS_MAX_BASE_RESOURCES', '50000'))
        if maximum < 1 or len(rows) > maximum:
            raise RuntimeError('TRS Base exceeds OSLC_TRS_MAX_BASE_RESOURCES; raise the configured limit before rebasing')
        candidates: List[Dict[str, Any]] = []
        try:
            try:
                from backend.Services.ontology_upload_manager import OntologyUploadManager
            except ImportError:
                from Services.ontology_upload_manager import OntologyUploadManager
            listed = OntologyUploadManager.list_ontologies()
            for meta in listed.get('ontologies', []) if listed.get('status') == 'success' else []:
                ontology_id = str(meta.get('ontology_id') or '').strip()
                if ontology_id:
                    candidates.append({
                        'resource_uri': cls.ontology_resource_uri(ontology_id),
                        'title': meta.get('ontology_name') or meta.get('original_filename') or ontology_id,
                        'ontology_id': ontology_id,
                    })
        except Exception:
            # Graph resources still form a valid Base if the optional file registry
            # is unavailable; Neo4j-only ontologies remain represented as nodes.
            pass
        for row in rows:
            element_id = str(row.get('element_id') or '').strip()
            if not element_id:
                continue
            from backend.oslc_service.identity import resource_uri as linked_uri
            candidates.append({
                'resource_uri': linked_uri(cls.base_url(), {'uri': row.get('resource_uri_identity'), 'ontology_id': row.get('ontology_id')}, element_id),
                'title': row.get('title') or element_id,
                'element_id': element_id,
                'rdf_types': OSLCService.resource_domain_types(
                    row.get('labels') or [], row.get('domain_properties') or {}
                ),
            })
        latest_events = {}
        for event in reversed(state.get('events') or []):
            latest_events.setdefault(str(event.get('resource_uri') or ''), event)
        deleted = {cls._external_resource_uri(uri) for uri, event in latest_events.items() if event.get('event_type') == 'Deletion'}
        candidates = [candidate for candidate in candidates if candidate['resource_uri'] not in deleted]
        for event in latest_events.values():
            if str(event.get('event_type') or '') == 'Deletion':
                continue
            try:
                event_uri = cls._external_resource_uri(str(event.get('resource_uri') or ''))
            except ValueError:
                continue
            if event_uri == cls.base_resource_uri():
                continue
            candidates.append({'resource_uri': event_uri, 'title': event.get('title') or event_uri})

        seen = set()
        unique_members = []
        for candidate in candidates:
            uri = candidate.get('resource_uri')
            if not uri or uri in seen:
                continue
            seen.add(uri)
            unique_members.append(candidate)
        if len(unique_members) > maximum:
            raise RuntimeError('TRS Base exceeds OSLC_TRS_MAX_BASE_RESOURCES')
        snapshot_id = str(uuid.uuid4())
        snapshot = {'stream_id':state.get('stream_id'), 'members': unique_members, 'cutoff_order': int(state.get('counter') or 0),
                    'cutoff_event': (state.get('events') or [{}])[-1].get('event_id'),
                    'expires_at': (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat()}
        if cls._storage_backend() == 'postgres':
            cls._store.put('base:' + snapshot_id, snapshot)
        else:
            path = cls._storage_path().with_name('base-' + snapshot_id + '.json')
            temporary = path.with_suffix('.tmp')
            temporary.write_text(json.dumps(snapshot), encoding='utf-8')
            os.replace(temporary, path)
        return cls._base_page(snapshot_id, snapshot, 0, safe_limit)

    @classmethod
    def _base_page(cls, snapshot_id, snapshot, offset, limit):
        safe_limit = max(1, min(1000, int(limit)))
        if snapshot.get('stream_id') and snapshot['stream_id']!=cls._load().get('stream_id'):
            raise RuntimeError('TRS stream reset; restart from /oslc/trs/base')
        if snapshot.get('chunked'):
            from backend.oslc_service.trs_snapshot import read_page
            return read_page(cls, snapshot_id, snapshot, offset, safe_limit)
        members = snapshot['members'][offset:offset + safe_limit]
        next_offset = offset + len(members)
        more = next_offset < len(snapshot['members'])
        return {'uri': cls.base_resource_uri(), 'type': 'trs:Base', 'members': members,
                'count': len(members), 'total_count': len(snapshot['members']),
                'snapshot_id': snapshot_id, 'stream_id':snapshot.get('stream_id'), 'cutoff_order': snapshot['cutoff_order'],
                'cutoff_event': snapshot.get('cutoff_event'),
                'truncated': more, 'nextPage': f'{cls.base_resource_uri()}?snapshot_id={snapshot_id}&offset={next_offset}&limit={safe_limit}' if more else None}

    @classmethod
    def change_log(cls, *, after: int = 0, limit: int = 200) -> Dict[str, Any]:
        state = cls._load()
        events = [event for event in (state.get('events') or []) if int(event.get('order') or 0) > int(after)]
        events = events[:max(1, min(1000, int(limit or 200)))]
        first_retained_order = int(state.get('first_retained_order') or (events[0].get('order') if events else 0) or 0)
        rebase_required = bool((first_retained_order and int(after) < first_retained_order - 1)
                               or int(after) > int(state.get('counter') or 0))
        external_events = [cls._external_event(event) for event in events]
        return {
            'uri': f'{cls.base_url()}/oslc/trs/changelog',
            'type': 'trs:ChangeLog',
            'events': external_events,
            'count': len(external_events),
            'next_after': external_events[-1]['order'] if external_events else after,
            'first_retained_order': first_retained_order,
            'head_order': int(state.get('counter') or 0), 'stream_id':state.get('stream_id'),
            'rebase_required': rebase_required,
            'base': f'{cls.base_url()}/oslc/trs/base',
        }
