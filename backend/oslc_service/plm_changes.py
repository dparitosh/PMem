"""Windchill change requests as OSLC Change Management resources.

Read-only, like the rest of Change Control: the source is the Windchill event EIF retained (data pipeline,
speed_path_events) and its content artifact. Each change carries its Windchill number, title and state, the parts it
affects, its BOM lines and the Windchill ontology class it belongs to (config/windchill-ontology.json), and links to
its decision evidence. Windchill stays the system of record.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

FIELDS = ('event_id', 'standard', 'status', 'source_id', 'occurred_at', 'captured_at', 'artifact_id', 'reconciliation_id')
PROJECTION = {field: [field] for field in FIELDS}
ROUTE = '/changes'


@lru_cache(maxsize=1)
def _change_class() -> str:
    """The Windchill ontology class for a change request, from the same config the orchestration uses."""
    from backend.windchill_mcp.ontology_refresh import load_config
    config = load_config()
    prefix, _, local = config['types']['ChangeRequest']['class'].partition(':')
    return config['namespaces'][prefix] + local


def _content(artifact_id: str) -> dict:
    from backend.artifact_store import ArtifactStore
    _, path = ArtifactStore().resolve(artifact_id)
    payload = json.loads(Path(path).read_bytes())
    return payload.get('records') or payload


def _pipeline_base() -> str:
    from backend.eif_platform.service_urls import own_service_url
    return own_service_url('data-pipeline')


def normalize(record: dict, *, read=_content) -> dict | None:
    if record.get('standard') != 'windchill' or not record.get('event_id') or not record.get('artifact_id'):
        return None
    try:
        records = read(record['artifact_id'])
    except (OSError, ValueError, KeyError):
        return None
    number = str(records.get('change_number') or '')
    links = records.get('relationships') or []
    affected = sorted({str(x.get('target_id')) for x in links if x.get('source_type') == 'AffectedObject' and x.get('target_id')})
    bom_lines = sum(1 for x in links if x.get('source_type') == 'PartUse')
    event_id = record['event_id']
    outgoing = [{'predicate': 'http://www.w3.org/1999/02/22-rdf-syntax-ns#type', 'targetUri': _change_class()}]
    if record.get('reconciliation_id'):
        outgoing.append({'predicate': 'http://open-services.net/ns/cm#relatedChangeRequest',
                         'targetUri': _pipeline_base() + '/api/v1/pipeline/speed/plm/events/' + quote(event_id, safe='') + '/decision-evidence'})
    return {
        'identifier': event_id, 'record_key': 'plm_changes:' + event_id, 'source_kind': 'plm_changes',
        'category': 'Windchill change', 'owner_service': 'windchill', 'title': f'Windchill change {number}: {records.get("name") or ""}'.strip(': '),
        'request_number': number or None, 'source_status': records.get('state'), 'change_state': records.get('state'),
        'review_state': record.get('status'), 'execution_state': 'Decision evidence retained' if record.get('reconciliation_id') else 'Awaiting processing',
        'delivery_state': 'System of record: Windchill', 'needs_attention': False, 'read_only': True,
        'updated_at': str(record.get('captured_at') or record.get('occurred_at') or '')[:80], 'workspace': '#' + ROUTE,
        'currentness': 'The Windchill change as EIF received it; Windchill holds the current record',
        'evidence': {'change_number': number, 'affected_parts': affected, 'bom_lines': bom_lines,
                     'reconciliation_id': record.get('reconciliation_id'), 'source_id': record.get('source_id')},
        'domainProperties': {'oslc_cm:status': records.get('state') or '', 'dcterms:subject': affected},
        'outgoingLinks': outgoing,
        'type': 'oslc_cm:ChangeRequest',
    }
