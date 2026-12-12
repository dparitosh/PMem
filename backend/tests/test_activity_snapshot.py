"""Approvals and runs become reporting records; content and later records do not."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from rdflib import Graph, URIRef
from rdflib.namespace import RDF

from backend.data_pipeline_service.analytics_profiles import validate_profile
from backend.graph_service import activity_snapshot as source

NOW = datetime(2026, 1, 2, 12, tzinfo=timezone.utc)
ID = 'activity:20260102T120000Z'


def event(action, actor, at, revision):
    return {'action': action, 'actor': actor, 'at': at, 'revision': revision, 'reason': 'private reason'}


def data():
    operation = {'operation': 'tool', 'agent_id': None, 'workflow_id': 'single-tool:graph-analyst:graph.search', 'status': 'completed',
                 'started_at': '2026-01-02T09:00:00+00:00', 'deadline_at': '2026-01-02T09:30:00+00:00', 'duration_ms': 1500.0,
                 'tool_spans': [{'tool_id': 'graph.search', 'status': 'failed', 'duration_ms': 250.0}]}
    return {
        'changes': [('merges', 'Merge', 'one', {'number': 'CR-1', 'state': 'authorized', 'requested_by': 'ann', 'history': [
            event('submit', 'ann', '2026-01-02T08:00:00+00:00', 1), event('accept', 'bob', '2026-01-02T09:00:00+00:00', 2),
            event('authorize', 'bob', '2026-01-02T10:00:00+00:00', 3), event('cancel', 'bob', '2026-01-02T13:00:00+00:00', 4)]})],
        'operations': [('op', operation), ('stuck', {**operation, 'status': 'running', 'duration_ms': None, 'tool_spans': []}),
                       ('later', {**operation, 'started_at': '2026-01-02T12:30:00+00:00'})],
        'goals': [], 'results': [('cause-analysis', 'CAPA:1', {'accepted': False, 'created_at': '2026-01-02T09:00:00Z'})],
        'jobs': [('job', {'run_number': 'RUN-1', 'job_type': 'x', 'status': 'completed',
                          'started_at': '2026-01-02T09:00:00+00:00', 'completed_at': '2026-01-02T09:00:04+00:00'})],
    }


def test_snapshot_keeps_lifecycle_facts_up_to_the_cutoff():
    result = source.activity_snapshot(ID, loader=data, now=NOW)
    graph = Graph().parse(data=result['content'], format='nt')
    values = lambda name: sorted(str(item) for item in graph.objects(None, URIRef(source.NS + name)))
    count = lambda kind: len(list(graph.subjects(RDF.type, URIRef(source.NS + kind))))
    assert (count('Change'), count('Decision'), count('AgentRun'), count('ToolCall'), count('ProcessingJob')) == (1, 2, 3, 1, 1)
    assert [float(item) for item in values('hours_to_authorization')] == [2.0]
    assert values('same_requester_and_authorizer') == ['no']
    assert [float(item) for item in values('run_seconds')] == [1.5]
    assert 'interrupted' in values('status') and 'result checks not passed' in values('outcome')
    assert 'private reason' not in result['content']
    assert result['publication']['publication_id'] == source.activity_scopes(NOW)[0]['publication_id']


@pytest.mark.parametrize('identity,namespace,message', [
    ('activity:bad', '', 'from the list'), ('activity:20261399T000000Z', '', 'from the list'),
    ('activity:20260103T000000Z', '', 'future'), (ID, 'urn:x', 'no namespace')])
def test_invalid_requests_are_rejected(identity, namespace, message):
    with pytest.raises(ValueError, match=message):
        source.activity_snapshot(identity, namespace, loader=data, now=NOW)


def test_an_empty_register_is_not_reported_as_activity():
    with pytest.raises(ValueError, match='No approvals'):
        source.activity_snapshot(ID, loader=lambda: {name: [] for name in ('changes', 'operations', 'goals', 'results', 'jobs')}, now=NOW)


@pytest.mark.parametrize('name', ['eif-approvals', 'eif-agent-runs'])
def test_profiles_are_valid(name):
    path = Path(__file__).resolve().parents[2] / 'config/analytics-profiles' / (name + '.json')
    validate_profile(json.loads(path.read_text(encoding='utf-8'))['profile'])
