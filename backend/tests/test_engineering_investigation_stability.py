"""Stability of saved engineering analyses (audit windchill/agentic stability review, 2026-12-07):
races between save, confirm and decision; lost updates across threads and processes; an unreadable store."""
import os
import subprocess
import sys
import threading
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.engineering_investigation import routes, store
from backend.eif_platform.authorization import graph_read_identity

REPO = Path(__file__).resolve().parents[2]
BASE = '/api/v1/engineering-investigations/analyses'


def _client():
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[graph_read_identity] = lambda: 'tester'
    return TestClient(app)


def _confirmed(options=('OPT-A', 'OPT-B')):
    return store.create({'title': 't', 'text': 'x' * 30, 'status': 'confirmed', 'problems': [],
                         'draft': {'options': [{'id': o} for o in options]}, 'created_by': 'u', 'created_at': 'now', 'updated_at': 'now'})


def test_no_lost_updates_between_threads(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'PATH', tmp_path / 'analyses.json')
    record = store.create({'title': 'counter', 'count': 0})

    def bump():
        for _ in range(50):
            store.modify(record['id'], lambda r: ({'count': r['count'] + 1}, None))

    threads = [threading.Thread(target=bump) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert store.get(record['id'])['count'] == 400


def test_no_lost_updates_between_processes(tmp_path, monkeypatch):
    state = tmp_path / 'analyses.json'
    monkeypatch.setattr(store, 'PATH', state)  # this process reads the same file the workers write
    env = {**os.environ, 'EI_STATE_FILE': str(state), 'PYTHONPATH': str(REPO)}
    setup = subprocess.run([sys.executable, '-c',
                            'from backend.engineering_investigation import store\n'
                            'print(store.create({"title": "counter", "count": 0})["id"])'],
                           cwd=REPO, env=env, capture_output=True, text=True, timeout=120)
    assert setup.returncode == 0, setup.stderr
    record_id = setup.stdout.strip().splitlines()[-1]
    worker = ('import sys\nfrom backend.engineering_investigation import store\n'
              'for _ in range(25):\n'
              '    store.modify(sys.argv[1], lambda r: ({"count": r["count"] + 1}, None))\n')
    procs = [subprocess.Popen([sys.executable, '-c', worker, record_id], cwd=REPO, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(4)]
    for proc in procs:
        _, err = proc.communicate(timeout=300)
        assert proc.returncode == 0, err
    assert store.get(record_id)['count'] == 100


def test_only_one_of_concurrent_decisions_is_recorded(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'PATH', tmp_path / 'analyses.json')
    record = _confirmed()
    statuses = []
    lock = threading.Lock()

    def decide(option):
        response = _client().post(f"{BASE}/{record['id']}/decision", json={'option': option, 'rationale': 'r'})
        with lock:
            statuses.append(response.status_code)

    threads = [threading.Thread(target=decide, args=('OPT-A' if i % 2 else 'OPT-B',)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(statuses) == [200] + [409] * 7
    assert store.get(record['id'])['decision']['option'] in {'OPT-A', 'OPT-B'}


def test_save_after_confirm_is_refused_and_leaves_the_draft_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'PATH', tmp_path / 'analyses.json')
    record = _confirmed()
    before = store.get(record['id'])['draft']
    response = _client().put(f"{BASE}/{record['id']}", json={'draft': {'options': [{'id': 'OPT-Z'}]}})
    assert response.status_code == 409
    assert store.get(record['id'])['draft'] == before


def test_unreadable_store_returns_503_and_is_not_overwritten(tmp_path, monkeypatch):
    path = tmp_path / 'analyses.json'
    monkeypatch.setattr(store, 'PATH', path)
    damaged = b'{"ia-1": {"status": '  # truncated write
    path.write_bytes(damaged)
    client = _client()
    assert client.get(BASE).status_code == 503
    assert client.get(f'{BASE}/ia-1').status_code == 503
    assert client.post(f'{BASE}/ia-1/confirm').status_code == 503
    assert client.post(f'{BASE}/ia-1/decision', json={'option': 'OPT-A'}).status_code == 503
    assert path.read_bytes() == damaged


def test_store_with_a_non_object_document_is_reported_not_used(tmp_path, monkeypatch):
    path = tmp_path / 'analyses.json'
    monkeypatch.setattr(store, 'PATH', path)
    path.write_text('[1, 2, 3]', encoding='utf-8')
    assert _client().get(BASE).status_code == 503
    assert path.read_text(encoding='utf-8') == '[1, 2, 3]'


def test_failed_write_leaves_the_previous_store_and_no_temporary_files(tmp_path, monkeypatch):
    path = tmp_path / 'analyses.json'
    monkeypatch.setattr(store, 'PATH', path)
    record = store.create({'title': 'keep', 'count': 1})
    original = path.read_bytes()

    def explode(*_args, **_kwargs):
        raise OSError('disk full')
    monkeypatch.setattr(store.os, 'replace', explode)
    try:
        store.modify(record['id'], lambda r: ({'count': 2}, None))
    except OSError:
        pass
    monkeypatch.undo()
    assert path.read_bytes() == original
    assert not list(tmp_path.glob('*.tmp'))
