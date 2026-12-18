"""Windchill changes and parts as OSLC resources, from the Windchill events EIF retained.

Read-only, like the rest of Change Control: the source is the Windchill events EIF received (data pipeline,
speed_path_events) and their content artifacts. Windchill stays the system of record.

- One OSLC Change Management resource per Windchill change (oslc_cm:ChangeRequest), identified by its change
  number. Its newest received event gives its state; the older events are listed as its history.
- One OSLC Asset Management resource per part (oslc_am:Resource), identified by its part number, with the BOM:
  the parts it uses and the parts that use it, as links to their own part resources.
- Each change links to its parts, its decision evidence, its outcome (the change workspace) and its learning
  (summary) report. Each resource also carries its Windchill ontology class (config/windchill-ontology.json).
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

FIELDS = ('event_id', 'standard', 'status', 'source_id', 'occurred_at', 'captured_at', 'artifact_id', 'reconciliation_id')
PROJECTION = {field: [field] for field in FIELDS}
ROUTE = '/changes'
RDF_TYPE = 'http://www.w3.org/1999/02/22-rdf-syntax-ns#type'
DCTERMS_REFERENCES = 'http://purl.org/dc/terms/references'
RELATED_CHANGE = 'http://open-services.net/ns/cm#relatedChangeRequest'
SEE_ALSO = 'http://www.w3.org/2000/01/rdf-schema#seeAlso'
WC = 'http://IAE-depo.com/windchill-odata#'
PAGE = 1000


def max_events() -> int:
    """How many retained Windchill events are read to build the resources (OSLC_PLM_MAX_EVENTS, 1 to 100000)."""
    try:
        return max(1, min(100000, int(os.getenv('OSLC_PLM_MAX_EVENTS', '5000'))))
    except ValueError:
        return 5000


@lru_cache(maxsize=4)
def _class(kind: str) -> str:
    """The Windchill ontology class for a type, from the same config the orchestration uses."""
    from backend.windchill_mcp.ontology_refresh import load_config
    config = load_config()
    prefix, _, local = config['types'][kind]['class'].partition(':')
    return config['namespaces'][prefix] + local


def _content(artifact_id: str) -> dict:
    from backend.artifact_store import ArtifactStore
    _, path = ArtifactStore().resolve(artifact_id)
    payload = json.loads(Path(path).read_bytes())
    return payload.get('records') or payload


def _url(service: str) -> str:
    from backend.eif_platform.service_urls import own_service_url
    return own_service_url(service)


def _oslc_root() -> str:
    from backend.Services.oslc_service import OSLCService
    return OSLCService.config().base_url.rstrip('/') + '/oslc/change-control/records'


def part_uri(number: str) -> str:
    return _oslc_root() + '/plm_parts/' + quote(number, safe='')


def change_uri(number: str) -> str:
    return _oslc_root() + '/plm_changes/' + quote(number, safe='')


def events(registry) -> list[dict]:
    """The retained Windchill events, newest first, bounded by OSLC_PLM_MAX_EVENTS."""
    out, offset, limit = [], 0, max_events()
    while len(out) < limit:
        total, rows = registry.page(limit=min(PAGE, limit - len(out)), offset=offset, field='standard', value='windchill',
                                    order_field='captured_at', exclude_latest=True, projection=PROJECTION)
        out += [row for row in rows if isinstance(row, dict)]
        offset += len(rows)
        if not rows or offset >= total:
            break
    return sorted(out, key=lambda row: str(row.get('captured_at') or row.get('occurred_at') or ''), reverse=True)


def _upgrade(records) -> dict | None:
    """Events saved before 2026-12-09 carry Windchill's raw fields or only entities: read them the same way."""
    if not isinstance(records, dict):
        return None
    if records.get('change_number'):
        return records
    change = next((e for e in records.get('entities') or [] if isinstance(e, dict) and e.get('source_type') == 'ChangeRequest'), None)
    if change and change.get('source_id'):
        attributes = change.get('attributes') or {}
        return {**records, 'change_number': change['source_id'], 'name': attributes.get('name'), 'state': attributes.get('state')}
    if records.get('Number'):
        state = records.get('State')
        state = state.get('Value') if isinstance(state, dict) else state
        return {'change_number': records['Number'], 'name': records.get('Name'), 'state': state,
                'entities': records.get('entities') or [], 'relationships': records.get('relationships') or []}
    return None


def _loaded(rows: list[dict], read) -> list[tuple[dict, dict]]:
    out = []
    for row in rows:
        if row.get('standard') != 'windchill' or not row.get('event_id') or not row.get('artifact_id'):
            continue
        try:
            records = read(row['artifact_id'])
        except (OSError, ValueError, KeyError):
            continue
        records = _upgrade(records)
        if records:
            out.append((row, records))
    return out


def _change(number: str, history: list[tuple[dict, dict]]) -> dict:
    row, records = history[0]   # newest received event
    links = records.get('relationships') or []
    affected = sorted({str(x.get('target_id')) for x in links if x.get('source_type') == 'AffectedObject' and x.get('target_id')})
    bom_lines = sum(1 for x in links if x.get('source_type') == 'PartUse')
    outgoing = [{'predicate': RDF_TYPE, 'targetUri': _class('ChangeRequest')}]
    outgoing += [{'predicate': DCTERMS_REFERENCES, 'targetUri': part_uri(part)} for part in affected]
    for event, _ in history:
        if event.get('reconciliation_id'):
            outgoing.append({'predicate': RELATED_CHANGE, 'targetUri': _url('data-pipeline') + '/api/v1/pipeline/speed/plm/events/'
                             + quote(event['event_id'], safe='') + '/decision-evidence'})
            break
    agentic = _url('agentic') + '/api/v1/change-intelligence'
    outgoing.append({'predicate': SEE_ALSO, 'targetUri': f"{agentic}/changes/{quote(number, safe='')}"})          # outcome
    outgoing.append({'predicate': SEE_ALSO, 'targetUri': f"{agentic}/summary/CR/{quote(number, safe='')}"})       # learning report
    return {
        'identifier': number, 'record_key': 'plm_changes:' + number, 'source_kind': 'plm_changes',
        'category': 'Windchill change', 'owner_service': 'windchill', 'title': f'Windchill change {number}: {records.get("name") or ""}'.strip(': '),
        'request_number': number, 'source_status': records.get('state'), 'change_state': records.get('state'),
        'review_state': row.get('status'), 'execution_state': 'Decision evidence retained' if row.get('reconciliation_id') else 'Awaiting processing',
        'delivery_state': 'System of record: Windchill', 'needs_attention': False, 'read_only': True,
        'updated_at': str(row.get('captured_at') or row.get('occurred_at') or '')[:80], 'workspace': '#' + ROUTE,
        'currentness': 'The Windchill change as EIF last received it; Windchill holds the current record',
        'evidence': {'change_number': number, 'affected_parts': affected, 'bom_lines': bom_lines,
                     'reconciliation_id': row.get('reconciliation_id'), 'source_id': row.get('source_id'),
                     'received_events': [{'event_id': e.get('event_id'), 'captured_at': e.get('captured_at'), 'state': r.get('state')}
                                         for e, r in history],
                     'outcome': f"{agentic}/changes/{quote(number, safe='')}", 'learning_report': f"{agentic}/summary/CR/{quote(number, safe='')}"},
        'domainProperties': {'oslc_cm:status': records.get('state') or '', 'dcterms:subject': affected},
        'outgoingLinks': outgoing,
        'policy_assessment': None, 'receipt_retained': False,   # read-only: EIF holds no approval for a Windchill record
        'type': 'oslc_cm:ChangeRequest',
    }


def changes(rows: list[dict], read=_content) -> dict[str, dict]:
    """One resource per change number, newest event first."""
    grouped: dict[str, list[tuple[dict, dict]]] = {}
    for row, records in _loaded(rows, read):
        grouped.setdefault(str(records['change_number']), []).append((row, records))
    return {number: _change(number, history) for number, history in grouped.items()}


def parts(rows: list[dict], read=_content) -> dict[str, dict]:
    """One resource per part number, from the newest event that carries the part, with its BOM links."""
    found: dict[str, tuple[dict, dict]] = {}
    uses: dict[str, set[str]] = {}
    used_by: dict[str, set[str]] = {}
    changed_by: dict[str, set[str]] = {}
    for row, records in _loaded(rows, read):
        number = str(records['change_number'])
        for entity in records.get('entities') or []:
            if entity.get('source_type') == 'Part' and entity.get('source_id'):
                found.setdefault(str(entity['source_id']), (row, entity))   # rows are newest first
        for link in records.get('relationships') or []:
            source, target = str(link.get('source_id') or ''), str(link.get('target_id') or '')
            if link.get('source_type') == 'PartUse' and source and target:
                uses.setdefault(source, set()).add(target)
                used_by.setdefault(target, set()).add(source)
            elif link.get('source_type') == 'AffectedObject' and target:
                changed_by.setdefault(target, set()).add(number)
    out = {}
    for part, (row, entity) in found.items():
        attributes = entity.get('attributes') or {}
        outgoing = [{'predicate': RDF_TYPE, 'targetUri': _class('Part')}]
        outgoing += [{'predicate': WC + 'usesPart', 'targetUri': part_uri(child)} for child in sorted(uses.get(part, ()))]
        outgoing += [{'predicate': WC + 'usedBy', 'targetUri': part_uri(parent)} for parent in sorted(used_by.get(part, ()))]
        outgoing += [{'predicate': DCTERMS_REFERENCES, 'targetUri': change_uri(change)} for change in sorted(changed_by.get(part, ()))]
        out[part] = {
            'identifier': part, 'record_key': 'plm_parts:' + part, 'source_kind': 'plm_parts', 'category': 'Windchill part',
            'owner_service': 'windchill', 'title': f"Windchill part {part}: {attributes.get('name') or ''}".strip(': '),
            'source_status': attributes.get('state'), 'change_state': attributes.get('state'), 'review_state': None,
            'execution_state': None, 'delivery_state': 'System of record: Windchill', 'needs_attention': False, 'read_only': True,
            'updated_at': str(row.get('captured_at') or row.get('occurred_at') or '')[:80], 'workspace': '#' + ROUTE,
            'currentness': 'The part as EIF last received it with a change; Windchill holds the current record',
            'evidence': {'part_number': attributes.get('part_number') or part, 'revision': attributes.get('revision'), 'view': attributes.get('view'),
                         'uses': sorted(uses.get(part, ())), 'used_by': sorted(used_by.get(part, ())),
                         'changes': sorted(changed_by.get(part, ()))},
            'domainProperties': {'dcterms:identifier': part, 'oslc_cm:status': attributes.get('state') or ''},
            'outgoingLinks': outgoing,
            'policy_assessment': None, 'receipt_retained': False,
            'type': 'oslc_am:Resource',
        }
    return out


def _memo(read):
    cache = {}

    def cached(artifact_id):
        if artifact_id not in cache:
            cache[artifact_id] = read(artifact_id)
        return cache[artifact_id]
    return cached


def page(kind: str, registry, limit: int, offset: int, read=_content) -> tuple[int, list[dict], int]:
    """(total, resources for this page, events that could not be read) for plm_changes or plm_parts."""
    rows, read = events(registry), _memo(read)
    resources = changes(rows, read) if kind == 'plm_changes' else parts(rows, read)
    ordered = sorted(resources.values(), key=lambda r: (r['updated_at'], r['identifier']), reverse=True)
    unreadable = sum(1 for row in rows if row.get('standard') == 'windchill' and row.get('artifact_id')) - len(_loaded(rows, read))
    return len(ordered), ordered[offset:offset + limit], unreadable


def get(kind: str, identifier: str, registry, read=_content) -> dict | None:
    rows = events(registry)
    return (changes(rows, read) if kind == 'plm_changes' else parts(rows, read)).get(identifier)


def trs_members(registry, read=_content):
    """TRS base members: every Windchill change and part resource."""
    rows, read = events(registry), _memo(read)
    for number in sorted(changes(rows, read)):
        yield {'resource_uri': change_uri(number), 'title': f'Windchill change {number}'}
    for number in sorted(parts(rows, read)):
        yield {'resource_uri': part_uri(number), 'title': f'Windchill part {number}'}
