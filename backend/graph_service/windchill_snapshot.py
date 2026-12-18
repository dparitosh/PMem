"""Windchill changes, parts, BOM and CAPAs as bounded RDF, for the same reporting route as other sources.

Read-only. Sources: the Windchill events EIF retained (changes, affected parts, BOM; newest record of each change)
and the poller state (Windchill changes and CAPAs the process agents work on: state, owner, agent status).
Classes are sub-classes of the Windchill ontology classes in config/windchill-ontology.json, which map to CEIM.
Each snapshot covers records received up to its cutoff time. Windchill stays the system of record.
"""
import json
import re
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import quote

from rdflib import Graph, Literal, URIRef
from rdflib.namespace import DCTERMS, OWL, RDF, RDFS, XSD

WINDCHILL_PREFIX = 'windchill:'
NS = 'urn:pmem:windchill:'
MAX_RECORDS = 10000
# Snapshot class -> Windchill ontology type in config/windchill-ontology.json
CLASSES = {'Change': 'ChangeRequest', 'Part': 'Part', 'CAPA': 'CAPA', 'Owner': None}


def windchill_scopes(now=None):
    stamp = (now or datetime.now(timezone.utc)).strftime('%Y%m%dT%H%M%SZ')
    return [{'ontology_id': WINDCHILL_PREFIX + stamp, 'publication_id': 'windchill-until-' + stamp,
             'name': 'Windchill changes, parts and CAPAs'}]


def _time(value):
    try:
        found = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    return found if found.tzinfo else found.replace(tzinfo=timezone.utc)


def _parent(kind):
    if not CLASSES[kind]:
        return 'http://www.w3.org/ns/prov#Agent'
    from backend.oslc_service.plm_changes import _class
    try:
        return _class(CLASSES[kind])
    except KeyError:
        return None


def load():
    """(events newest first as (row, records), poller state)."""
    from backend.mesh_store import PostgresRegistry
    from backend.oslc_service import plm_changes
    from backend.windchill_mcp.poller import state_file
    rows = plm_changes.events(PostgresRegistry('speed_path_events'))
    loaded = plm_changes._loaded(rows, plm_changes._memo(plm_changes._content))
    path = state_file()
    state = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    return loaded, state


class _Builder:
    def __init__(self):
        self.graph = Graph()
        self.seen = set()
        for name in CLASSES:
            self.graph.add((URIRef(NS + name), RDF.type, OWL.Class))
            parent = _parent(name)
            if parent:
                self.graph.add((URIRef(NS + name), RDFS.subClassOf, URIRef(parent)))

    def record(self, kind, key, label, **values):
        subject = URIRef(NS + kind.lower() + ':' + quote(str(key), safe=''))
        if subject not in self.seen:
            self.seen.add(subject)
            self.graph.add((subject, RDF.type, OWL.NamedIndividual))
            self.graph.add((subject, RDF.type, URIRef(NS + kind)))
            self.graph.add((subject, RDFS.label, Literal(str(label))))
            self.graph.add((subject, DCTERMS.identifier, Literal(str(key))))
            for name, value in values.items():
                if value is None or value == '':
                    continue
                self.graph.add((subject, URIRef(NS + name), Literal(value, datatype=XSD.decimal) if isinstance(value, Decimal)
                                else Literal(str(value))))
        return subject

    def link(self, subject, name, target):
        self.graph.add((subject, URIRef(NS + name), target))


def build(data, cutoff):
    loaded, state = data
    made = _Builder()
    inside = lambda value: (lambda at: at is not None and at <= cutoff)(_time(value))
    day = lambda value: _time(value).date().isoformat()
    process = state.get('process') or {}
    tracked = state.get('changes') or {}

    first_seen, latest = {}, {}
    for row, records in loaded:                       # newest first
        at = row.get('captured_at') or row.get('occurred_at')
        if not inside(at):
            continue
        number = str(records['change_number'])
        first_seen[number] = at                        # ends as the oldest received event
        latest.setdefault(number, records)
    for number, records in latest.items():
        links = records.get('relationships') or []
        affected = sorted({str(x['target_id']) for x in links if x.get('source_type') == 'AffectedObject' and x.get('target_id')})
        agent = process.get('CR:' + number) or {}
        stage = (tracked.get(number) or {}).get('stage')
        change = made.record('Change', number, f"{number} {records.get('name') or ''}".strip(), status=records.get('state'),
                             received=day(first_seen[number]), eif_stage=stage, agent_status=agent.get('status'),
                             eif_decision='yes' if (tracked.get(number) or {}).get('eif_change_request') else 'no',
                             affected_parts=Decimal(len(affected)))
        if agent.get('owner'):
            made.link(change, 'owned_by', made.record('Owner', agent['owner'], agent['owner']))
        parts = {str(e['source_id']): e.get('attributes') or {} for e in records.get('entities') or []
                 if e.get('source_type') == 'Part' and e.get('source_id')}
        for part, attributes in parts.items():
            made.record('Part', part, f"{part} {attributes.get('name') or ''}".strip(), status=attributes.get('state'),
                        revision=attributes.get('revision'), view=attributes.get('view'))
        for part in affected:
            made.link(change, 'affects', made.record('Part', part, part))
        for link in links:
            if link.get('source_type') == 'PartUse' and link.get('source_id') and link.get('target_id'):
                made.link(made.record('Part', link['source_id'], link['source_id']), 'uses_part',
                          made.record('Part', link['target_id'], link['target_id']))

    for key, entry in process.items():
        if entry.get('kind') != 'CAPA' or not entry.get('number') or not inside(entry.get('checked_at')):
            continue
        capa = made.record('CAPA', entry['number'], f"{entry['number']} {entry.get('title') or ''}".strip(),
                           status=entry.get('state'), checked=day(entry['checked_at']), agent_status=entry.get('status'))
        if entry.get('owner'):
            made.link(capa, 'owned_by', made.record('Owner', entry['owner'], entry['owner']))
    if len(made.seen) > MAX_RECORDS:
        raise ValueError(f'More than {MAX_RECORDS} Windchill records in one snapshot')
    return made.graph


def windchill_snapshot(identity, namespace='', *, loader=load, now=None):
    stamp = identity[len(WINDCHILL_PREFIX):]
    if namespace:
        raise ValueError('Windchill records have no namespace partition; leave it blank')
    if not re.fullmatch(r'\d{8}T\d{6}Z', stamp):
        raise ValueError('Select Windchill changes, parts and CAPAs from the list')
    try:
        cutoff = datetime.strptime(stamp, '%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
    except ValueError:
        raise ValueError('Select Windchill changes, parts and CAPAs from the list') from None
    if cutoff > (now or datetime.now(timezone.utc)):
        raise ValueError('The snapshot time is in the future; refresh the source list')
    graph = build(loader(), cutoff)
    if len(graph) <= 3 * len(CLASSES):
        raise ValueError('No Windchill records are retained yet')
    content = graph.serialize(format='nt', encoding='utf-8')
    if len(graph) > 250000 or len(content) > 25 * 1024 * 1024:
        raise ValueError('Windchill records exceed the snapshot limit')
    return {'content': content.decode(), 'format': 'nt', 'ontology_id': identity, 'namespace': '',
            'publication': {'publication_id': 'windchill-until-' + stamp, 'artifact_sha256': None}, 'triples': len(graph),
            'scope': 'Windchill changes, parts, BOM and CAPAs EIF received up to the snapshot time. Windchill holds the current records.'}


# ---- history source -------------------------------------------------------------------------------------------
# The same class and entity IRIs as the snapshot, so analytics history joins the reporting rows.

def entity_iri(kind, key):
    return NS + kind.lower() + ':' + quote(str(key), safe='')


def history_observations(after='', *, loader=load):
    """Observations for analytics history: one per Windchill event received after the checkpoint (changes) and one
    per CAPA content version the poller saw. Values are keyed by the snapshot's property IRIs."""
    loaded, state = loader()
    out = []
    for row, records in loaded:
        received = str(row.get('captured_at') or '')
        at = _time(row.get('occurred_at')) or _time(received)
        if not at or (after and received <= after) or not row.get('event_id'):
            continue
        number = str(records['change_number'])
        out.append({'observation_key': 'event:' + str(row['event_id']), 'class_iri': NS + 'Change', 'entity_iri': entity_iri('Change', number),
                    'observed_at': at, 'received': received,
                    'values': {NS + 'status': records.get('state'), NS + 'name': records.get('name')}})
    for entry in (state.get('process') or {}).values():
        at = _time(entry.get('checked_at'))
        if entry.get('kind') != 'CAPA' or not entry.get('number') or not at:
            continue
        out.append({'observation_key': f"capa:{entry['number']}:{entry.get('modified') or entry.get('state')}", 'class_iri': NS + 'CAPA',
                    'entity_iri': entity_iri('CAPA', entry['number']), 'observed_at': at, 'received': '',
                    'values': {NS + 'status': entry.get('state'), NS + 'owner': entry.get('owner'), NS + 'name': entry.get('title')}})
    return out
