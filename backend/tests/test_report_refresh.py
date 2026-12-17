"""Scheduled report refresh: snapshot, prepare, carried model approval, reporting tables."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from backend.data_pipeline_service import report_refresh as rr

NOW = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
ENTRY = {'name': 'Windchill changes and quality', 'source': 'windchill:', 'model_name': 'Windchill changes and quality', 'interval_hours': 24}


class Jobs:
    def __init__(self):
        self.runs, self.queued = {}, []

    def enqueue(self, definition, payload, *, correlation_id):
        run_id = f'run-{len(self.queued) + 1}'
        self.queued.append((definition['job_type'], payload))
        self.runs[run_id] = {'run_id': run_id, 'status': 'queued'}
        return self.runs[run_id]

    def finish(self, run_id, output, status='completed'):
        self.runs[run_id] = {'run_id': run_id, 'status': status, 'output': output}


@pytest.fixture
def jobs(monkeypatch):
    monkeypatch.setattr(rr, '_definition', lambda job_type: {'job_id': job_type, 'version': '1.0.0', 'job_type': job_type})
    return Jobs()


def step(state, jobs, carried=None, now=NOW, model=None):
    base = {'model_id': 'a' * 64, 'name': ENTRY['model_name'], 'version': '1.0.0', 'definition': {}, 'approved_by': 'owner'}
    return rr.advance(ENTRY, state, now=now, get_run=jobs.runs.get, enqueue=jobs.enqueue, result=lambda run: run['output'],
                      model=model or (lambda name: base), carry=lambda b, d: (carried.append((b, d)) if carried is not None else None) or 'm' * 64)


def test_a_refresh_runs_the_approved_workflows_in_order_and_carries_the_approval(jobs):
    carried = []
    state = step({}, jobs)
    assert state['stage'] == 'snapshot' and jobs.queued[0][0] == 'graph-source-snapshot'
    snapshot = jobs.queued[0][1]
    assert snapshot['ontology_id'] == 'windchill:20261218T120000Z' and snapshot['graph_publication_id'] == 'windchill-until-20261218T120000Z'
    assert snapshot['execution_actor'] == rr.ACTOR
    assert step(state, jobs) == state                                   # still running: nothing new
    jobs.finish('run-1', {'source_id': 'metadata:s1', 'source': {'artifact_id': 'sha256:' + 'b' * 64}})
    state = step(state, jobs)
    assert state['stage'] == 'prepare' and jobs.queued[1] == ('rdf-semantic-materialize', {'source_id': 'metadata:s1', 'artifact_id': 'sha256:' + 'b' * 64, 'execution_actor': rr.ACTOR})
    jobs.finish('run-2', {'dataset_id': 'd' * 64})
    state = step(state, jobs, carried)
    assert state['stage'] == 'report' and carried[0][1] == 'd' * 64
    assert jobs.queued[2][1]['analytics_model_id'] == 'm' * 64 and jobs.queued[2][1]['algorithm'] == 'business-mart'
    jobs.finish('run-3', {'mart': {'mart_id': 'x' * 64}})
    state = step(state, jobs)
    assert state['stage'] == 'idle' and state['mart_id'] == 'x' * 64
    assert step(state, jobs, now=NOW + timedelta(hours=1)) == state     # not due yet
    assert step({**state, 'started_at': NOW.isoformat()}, jobs, now=NOW + timedelta(hours=25))['stage'] == 'snapshot'


def test_without_an_approved_model_the_refresh_waits_for_a_person(jobs):
    state = step({}, jobs)
    jobs.finish('run-1', {'source_id': 's', 'source': {'artifact_id': 'a'}})
    state = step(state, jobs)
    jobs.finish('run-2', {'dataset_id': 'd' * 64})
    state = step(state, jobs, model=lambda name: None)
    assert state['stage'] == 'blocked' and 'Approve a reporting model' in state['detail'] and len(jobs.queued) == 2


def test_a_failed_run_stops_the_refresh_until_the_next_interval(jobs):
    state = step({}, jobs)
    jobs.finish('run-1', {}, status='failed')
    state = step(state, jobs)
    assert state['stage'] == 'failed' and 'graph-source-snapshot' in state['detail']
    assert step(state, jobs, now=NOW + timedelta(hours=1)) == state


def test_an_unapproved_workflow_blocks_instead_of_running(monkeypatch):
    monkeypatch.setattr(rr, '_definition', lambda job_type: None)
    state = rr.advance(ENTRY, {}, now=NOW, get_run=lambda _: None, enqueue=lambda *a, **k: pytest.fail('ran'))
    assert state['stage'] == 'blocked' and 'graph-source-snapshot' in state['detail']


def test_the_carried_model_is_the_identical_approved_definition(monkeypatch):
    import hashlib
    from backend.data_pipeline_service import analytics_models
    seen = {}

    def create(dataset_id, name, version, definition, actor):
        canonical = {'dataset_id': dataset_id, 'name': name, 'version': version, 'definition': definition}
        seen['actor'] = actor
        return hashlib.sha256(json.dumps(canonical, sort_keys=True, separators=(',', ':')).encode()).hexdigest()

    class Cursor:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, sql, args): seen['approved_by'] = args[0]

    class Db:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def transaction(self): return self
        def cursor(self): return Cursor()

    class Registry:
        def __init__(self, namespace): pass
        def _connect(self): return Db()

    monkeypatch.setattr(analytics_models, 'create_model', create)
    monkeypatch.setattr('backend.mesh_store.PostgresRegistry', Registry)
    base = {'model_id': 'f' * 64, 'name': 'Windchill changes and quality', 'version': '1.0.0', 'definition': {'profile': {}}, 'approved_by': 'Quality owner'}
    rr.carry_model(base, 'd' * 64)
    assert seen['actor'] == rr.ACTOR and seen['approved_by'].startswith('Quality owner (refresh of model ffffffffffff')
    monkeypatch.setattr(analytics_models, 'create_model', lambda *a: '0' * 64)     # a different definition
    with pytest.raises(ValueError, match='does not match'):
        rr.carry_model(base, 'd' * 64)


def test_shipped_config_is_valid_and_off_by_default(monkeypatch):
    entries = rr.load_config()
    assert {e['source'] for e in entries} <= set(rr.STAMPED_SOURCES) and len(entries) == 2
    monkeypatch.delenv('EIF_REPORT_REFRESH_ENABLED', raising=False)
    assert rr.enabled() is False and rr.scan_once() == []


def test_bad_config_is_rejected(tmp_path):
    path = tmp_path / 'r.json'
    path.write_text(json.dumps({'refreshes': [{'name': 'x', 'source': 'import:', 'model_name': 'x'}]}))
    with pytest.raises(ValueError, match='source'):
        rr.load_config(str(path))
