"""Instance linking for Windchill data, run by the poller (WINDCHILL_INSTANCE_LINK_ENABLED).

Reuses the governed path a person uses on the Import page, step by step over poller cycles:
1. The newest received record of each Windchill change (parts, BOM and affected parts) becomes one JSON file.
2. A draft import change is opened and the file is uploaded to it (ingestion service, INGESTION_WRITE_TOKEN).
3. When the import has parsed, a Bridge link preview is requested against the configured ontology.

Nothing is published: the preview's links wait for a person to approve them (Bridge publish, Change Control).
A new file is sent only when the Windchill content changed since the last one.
"""
from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Mapping

import httpx

READY = {'ready_for_commit', 'completed'}
FAILED = {'failed', 'cancelled'}
FILENAME = 'windchill-instances.json'


class LinkSettings:
    def __init__(self, env: Mapping[str, str] | None = None):
        from backend.eif_platform.service_urls import own_service_url, service_url
        env = os.environ if env is None else env
        self.ontology_id = env.get('WINDCHILL_INSTANCE_LINK_ONTOLOGY', '').strip()
        self.write_token = env.get('INGESTION_WRITE_TOKEN', '').strip()
        self.read_token = env.get('GRAPH_READ_TOKEN', '').strip()
        self.ingestion_base = service_url('INGESTION_SERVICE_URL', 'http://127.0.0.1:8014/api/v1')
        self.agentic_base = (env.get('EIF_AGENTIC_BASE', '').strip() or own_service_url('agentic', env)).rstrip('/')


def _records(read_events=None) -> list[dict]:
    """Newest received record of each Windchill change, read from the retained events."""
    from backend.oslc_service import plm_changes
    if read_events is None:
        from backend.mesh_store import PostgresRegistry
        rows = plm_changes.events(PostgresRegistry('speed_path_events'))
        loaded = plm_changes._loaded(rows, plm_changes._memo(plm_changes._content))
    else:
        loaded = read_events()
    latest: dict[str, dict] = {}
    for _, records in loaded:           # newest first
        latest.setdefault(str(records['change_number']), records)
    return list(latest.values())


def build_document(changes: list[dict]) -> dict:
    """One JSON file the import's record mapping reads without a saved profile:
    one list per Windchill type; *_ids fields become named links (uses_part, affected_part)."""
    by_type: dict[str, dict[str, dict]] = {}
    uses: dict[str, set[str]] = {}
    affected: dict[str, set[str]] = {}
    for records in changes:
        number = str(records['change_number'])
        for entity in records.get('entities') or []:
            kind, identifier = entity.get('source_type'), entity.get('source_id')
            if not kind or not identifier:
                continue
            row = {'id': str(identifier), **{k: v for k, v in (entity.get('attributes') or {}).items()
                                              if isinstance(v, (str, int, float, bool)) and k != 'id'}}
            by_type.setdefault(str(kind), {}).setdefault(str(identifier), row)
        by_type.setdefault('ChangeRequest', {}).setdefault(number, {'id': number, 'name': records.get('name') or number,
                                                                     'state': records.get('state') or ''})
        for link in records.get('relationships') or []:
            source, target = str(link.get('source_id') or ''), str(link.get('target_id') or '')
            if not source or not target:
                continue
            if link.get('source_type') == 'PartUse':
                uses.setdefault(source, set()).add(target)
            elif link.get('source_type') == 'AffectedObject':
                affected.setdefault(number, set()).add(target)
    parts = by_type.get('Part', {})
    for part, children in uses.items():
        if part in parts:
            parts[part]['uses_part_ids'] = sorted(c for c in children if c in parts)
    for number, targets in affected.items():
        by_type['ChangeRequest'][number]['affected_part_ids'] = sorted(t for t in targets if t in parts)
    return {kind: [rows[k] for k in sorted(rows)] for kind, rows in sorted(by_type.items())}


def _auth(token: str) -> dict[str, str]:
    return {'Authorization': f'Bearer {token}'}


async def cycle(state: dict, settings: LinkSettings | None = None, *, read_events=None,
                transport: httpx.AsyncBaseTransport | None = None) -> str:
    settings = settings or LinkSettings()
    if not settings.ontology_id:
        return 'set WINDCHILL_INSTANCE_LINK_ONTOLOGY to the published ontology the links point to'
    if not settings.write_token or not settings.read_token:
        return 'INGESTION_WRITE_TOKEN and GRAPH_READ_TOKEN are needed'
    done: dict[str, Any] = state.setdefault('instance_link', {})
    async with httpx.AsyncClient(timeout=120, transport=transport) as http:
        if done.get('stage') == 'importing':
            reply = await http.get(f"{settings.ingestion_base}/import/status/{done['import_task_id']}", headers=_auth(settings.read_token))
            reply.raise_for_status()
            status = str(reply.json().get('status') or '')
            if status in FAILED:
                done['stage'] = 'failed'
                return f"import {done['import_task_id']} {status}; it is sent again when Windchill content changes"
            if status not in READY:
                return f"waiting for import {done['import_task_id']} ({status or 'unknown'})"
            reply = await http.post(f'{settings.agentic_base}/api/v1/workflows/bridge/previews', headers=_auth(settings.read_token),
                                    json={'ontology_id': settings.ontology_id, 'import_task_id': done['import_task_id']})
            reply.raise_for_status()
            done.update(stage='previewed', preview_id=reply.json().get('job_id'))
            return f"link preview {done['preview_id']} is waiting for approval"
        changes = _records(read_events)
        if not changes:
            return 'no Windchill data yet'
        document = build_document(changes)
        content = json.dumps(document, sort_keys=True, ensure_ascii=False).encode('utf-8')
        digest = hashlib.sha256(content + settings.ontology_id.encode('utf-8')).hexdigest()
        if digest == done.get('digest'):
            return 'up to date' + (f" (preview {done['preview_id']})" if done.get('preview_id') else '')
        reply = await http.post(f'{settings.ingestion_base}/import/changes', headers=_auth(settings.write_token),
                                data={'filename': FILENAME})
        reply.raise_for_status()
        change = reply.json()
        change_id = change.get('change_id') or change.get('task_id') or change.get('id')
        reply = await http.post(f'{settings.ingestion_base}/import/upload', headers=_auth(settings.write_token),
                                data={'change_id': str(change_id), 'ontology_id': settings.ontology_id, 'source_mapping': 'detect'},
                                files={'file': (FILENAME, content, 'application/json')})
        reply.raise_for_status()
        state['instance_link'] = {'digest': digest, 'stage': 'importing', 'import_task_id': reply.json()['task_id'],
                                  'records': sum(len(v) for v in document.values())}
        return f"import {state['instance_link']['import_task_id']} started ({state['instance_link']['records']} records)"
