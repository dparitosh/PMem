"""Approvals and agent runs as bounded RDF, so they use the same reporting route as other data.

Reads lifecycle fields only. Questions, answers, reasons, prompts, model names and
tool output are never selected. Each snapshot covers records up to its cutoff time.
"""
import re
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import quote

from rdflib import Graph, Literal, URIRef
from rdflib.namespace import DCTERMS, OWL, RDF, RDFS, XSD

ACTIVITY_PREFIX = 'activity:'
NS = 'urn:pmem:activity:'
MAX_RECORDS = 10000
PROV = 'http://www.w3.org/ns/prov#'
CLASSES = {'Change': 'http://open-services.net/ns/cm#ChangeRequest', 'Decision': PROV + 'Activity', 'Reviewer': PROV + 'Agent',
           'Agent': PROV + 'SoftwareAgent', 'AgentRun': PROV + 'Activity', 'Tool': PROV + 'Entity', 'ToolCall': PROV + 'Activity',
           'ProcessingJob': PROV + 'Activity'}
DECISIONS = {'accept': 'accepted', 'authorize': 'authorized', 'reject': 'returned', 'cancel': 'cancelled'}
# Retained Windchill results keep only the latest result per record and no duration.
RESULTS = {'windchill_rca_analyses': 'cause-analysis', 'windchill_capa_solutions': 'solution-recommendation',
           'windchill_summary_reports': 'summary-report'}
FAILED = {'failed', 'timed_out', 'interrupted'}


def activity_scopes(now=None):
    stamp = (now or datetime.now(timezone.utc)).strftime('%Y%m%dT%H%M%SZ')
    return [{'ontology_id': ACTIVITY_PREFIX + stamp, 'publication_id': 'activity-until-' + stamp,
             'name': 'EIF approvals and agent runs'}]


def _time(value):
    try:
        found = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    return found if found.tzinfo else found.replace(tzinfo=timezone.utc)


def _seconds(start, end):
    start, end = _time(start), _time(end)
    return None if not start or not end or end < start else Decimal(str(round((end - start).total_seconds(), 3)))


def _read(cursor, namespace, fields, where=''):
    """Select named JSON fields only; names are constants of this module."""
    body = ','.join(f"'{name}',value#>'{{{path}}}'" for name, path in fields.items())
    cursor.execute(f'SELECT key,jsonb_build_object({body}) FROM eif_registry WHERE namespace=%s {where} ORDER BY key LIMIT {MAX_RECORDS + 1}', (namespace,))
    rows = cursor.fetchall()
    if len(rows) > MAX_RECORDS:
        raise ValueError(f'More than {MAX_RECORDS} activity records in one register; archive older records first')
    return rows


def load():
    from backend.mesh_store import PostgresRegistry
    from backend.oslc_service.change_control import SOURCES
    with PostgresRegistry('activity_snapshot')._connect() as db, db.transaction(), db.cursor() as cursor:
        cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        return {
            'changes': [(kind, source[1], key, value) for kind, source in SOURCES.items()
                        for key, value in _read(cursor, source[0], {
                            'number': 'change_request,request_number', 'state': 'change_request,state',
                            'requested_by': 'change_request,requested_by', 'history': 'change_request,history'},
                            "AND jsonb_typeof(value->'change_request')='object'")],
            'operations': _read(cursor, 'agentic_observability', {name: name for name in (
                'operation', 'agent_id', 'workflow_id', 'status', 'started_at', 'deadline_at', 'duration_ms', 'tool_spans')}),
            'goals': _read(cursor, 'agentic_goal_runs_v1', {name: name for name in ('agent_id', 'status', 'created_at', 'completed_at')}),
            'results': [(agent, key, value) for namespace, agent in RESULTS.items()
                        for key, value in _read(cursor, namespace, {'accepted': 'accepted', 'created_at': 'created_at'})],
            'jobs': _read(cursor, 'data_job_runs', {name: name for name in ('run_number', 'job_type', 'status', 'started_at', 'completed_at')}),
        }


class _Builder:
    def __init__(self):
        self.graph = Graph()
        for name, parent in CLASSES.items():
            self.graph.add((URIRef(NS + name), RDF.type, OWL.Class))
            self.graph.add((URIRef(NS + name), RDFS.subClassOf, URIRef(parent)))

    def record(self, kind, key, label, **values):
        subject = URIRef(NS + kind.lower() + ':' + quote(str(key), safe=''))
        self.graph.add((subject, RDF.type, OWL.NamedIndividual))
        self.graph.add((subject, RDF.type, URIRef(NS + kind)))
        self.graph.add((subject, RDFS.label, Literal(str(label))))
        self.graph.add((subject, DCTERMS.identifier, Literal(str(key))))
        for name, value in values.items():
            if value is None or value == '':
                continue
            self.graph.add((subject, URIRef(NS + name), value if isinstance(value, URIRef)
                            else Literal(value, datatype=XSD.decimal) if isinstance(value, Decimal) else Literal(str(value))))
        return subject

    def link(self, subject, name, target):
        self.graph.add((subject, URIRef(NS + name), target))


def build(data, cutoff):
    made = _Builder()
    inside = lambda value: (lambda at: at is not None and at <= cutoff)(_time(value))
    day = lambda value: _time(value).date().isoformat()

    for kind, category, key, row in data['changes']:
        history = [item for item in row['history'] or [] if inside(item.get('at'))]
        if not history:
            continue
        submitted = [item['at'] for item in history if item['action'] == 'submit']
        granted = next((item for item in reversed(history) if item['action'] == 'authorize'), None)
        waited = _seconds(submitted[-1], granted['at']) if granted and submitted else None
        requester = row['requested_by']
        change = made.record('Change', kind + ':' + key, row['number'] or key, category=category, status=row['state'], opened=day(history[0]['at']),
                             hours_to_authorization=round(waited / 3600, 4) if waited is not None else None,
                             same_requester_and_authorizer=('yes' if granted['actor'] == requester else 'no') if granted else None)
        if requester:
            made.link(change, 'requested_by', made.record('Reviewer', requester, requester))
        for item in history:
            if item['action'] in DECISIONS:
                decision = made.record('Decision', f"{kind}:{key}:{item['revision']}", f"{row['number'] or key} {DECISIONS[item['action']]}",
                                       outcome=DECISIONS[item['action']], decided=day(item['at']))
                made.link(change, 'decision', decision)
                made.link(decision, 'decided_by', made.record('Reviewer', item['actor'], item['actor']))

    def run(key, agent, status, at, seconds, spans=()):
        subject = made.record('AgentRun', key, f'{agent} {day(at)}', status=status, outcome='failed' if status in FAILED else status,
                              started=day(at), run_seconds=seconds)
        made.link(subject, 'performed_by', made.record('Agent', agent, agent))
        for index, span in enumerate(spans):
            took = span.get('duration_ms')
            call = made.record('ToolCall', f'{key}:{index}', span['tool_id'], status=span['status'],
                               outcome='failed' if span['status'] in FAILED else span['status'],
                               call_seconds=None if took is None else Decimal(str(took)) / 1000)
            made.link(subject, 'tool_call', call)
            made.link(call, 'used_tool', made.record('Tool', span['tool_id'], span['tool_id']))

    for key, row in data['operations']:
        if not inside(row['started_at']):
            continue
        workflow = str(row['workflow_id'] or '')
        agent = row['agent_id'] or (workflow.split(':')[1] if workflow.startswith('single-tool:') and workflow.count(':') >= 2 else None) \
            or workflow or str(row['operation']).split(':')[0].replace('_', '-')
        status, deadline = row['status'], _time(row['deadline_at'])
        if status == 'running' and deadline and deadline <= cutoff:
            status = 'interrupted'  # Same rule as the Admin run monitor.
        took = row['duration_ms'] if status != 'running' else None
        run(key, agent, status, row['started_at'], None if took is None else Decimal(str(took)) / 1000, row['tool_spans'] or ())
    for key, row in data['goals']:
        if inside(row['created_at']):
            run(key, row['agent_id'] or 'goal-runner', row['status'], row['created_at'], _seconds(row['created_at'], row['completed_at']))
    for agent, key, row in data['results']:
        if inside(row['created_at']):
            run(agent + ':' + key, agent, 'completed' if row['accepted'] else 'result checks not passed', row['created_at'], None)
    for key, row in data['jobs']:
        if inside(row['started_at']):
            made.record('ProcessingJob', key, row['run_number'] or key, job_type=row['job_type'], status=row['status'],
                        outcome='failed' if row['status'] in FAILED else row['status'], started=day(row['started_at']),
                        job_seconds=_seconds(row['started_at'], row['completed_at']))
    return made.graph


def activity_snapshot(identity, namespace='', *, loader=load, now=None):
    stamp = identity[len(ACTIVITY_PREFIX):]
    if namespace:
        raise ValueError('Approvals and agent runs have no namespace partition; leave it blank')
    if not re.fullmatch(r'\d{8}T\d{6}Z', stamp):
        raise ValueError('Select approvals and agent runs from the list')
    try:
        cutoff = datetime.strptime(stamp, '%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
    except ValueError:
        raise ValueError('Select approvals and agent runs from the list') from None
    if cutoff > (now or datetime.now(timezone.utc)):
        raise ValueError('The snapshot time is in the future; refresh the source list')
    graph = build(loader(), cutoff)
    if len(graph) <= 2 * len(CLASSES):
        raise ValueError('No approvals or agent runs are recorded yet')
    content = graph.serialize(format='nt', encoding='utf-8')
    if len(graph) > 250000 or len(content) > 25 * 1024 * 1024:
        raise ValueError('Activity exceeds the snapshot limit; archive older records first')
    return {'content': content.decode(), 'format': 'nt', 'ontology_id': identity, 'namespace': '',
            'publication': {'publication_id': 'activity-until-' + stamp, 'artifact_sha256': None}, 'triples': len(graph),
            'scope': 'Approval and run records up to the snapshot time. Questions, answers, reasons and model names are excluded.'}
