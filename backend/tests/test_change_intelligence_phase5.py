"""Change intelligence Phase 5: sandbox write-back. Stale ETag, duplicate requests and partial failure are handled;
a reread confirms the transfer."""
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from backend.agentic_service import change_intelligence_routes as routes
from backend.eif_platform.authorization import graph_read_identity

BASE = '/api/v1/change-intelligence'
KEY = {'X-Approval-Key': 'ccb-key'}


@pytest.fixture
def mods(tmp_path, monkeypatch):
    routes._module()
    from computer_oem_npi import change, change_workflow, change_writeback
    monkeypatch.setattr(change, 'STORE', tmp_path / 'change-intake.json')
    monkeypatch.setattr(change_writeback, 'SANDBOX', tmp_path / 'plm-sandbox.json')
    monkeypatch.setattr(change_writeback, 'FAULTS', {})
    monkeypatch.setattr(change_workflow, '_sleep', lambda seconds: None)
    return change_workflow, change_writeback


@pytest.fixture
def client(mods, monkeypatch):
    def verified(key, role):
        if key != 'ccb-key':
            raise HTTPException(403, 'invalid key')
        return 'CCB Member'
    monkeypatch.setattr(routes._viewer(), 'verified_member', verified)
    app = FastAPI(); app.include_router(routes.router)
    app.dependency_overrides[graph_read_identity] = lambda: 'analyst-1'
    return TestClient(app)


def _approved(client):
    workflow = client.post(f'{BASE}/workflows', json={'change_order': 'ECO-NB14-0031', 'sites': ['SITE-AUS']}).json()
    scenario = client.get(f"{BASE}/scenarios/{workflow['scenario']}").json()
    plan_hash = client.post(f"{BASE}/scenarios/{scenario['id']}/submissions", json={}, headers={'If-Match': str(scenario['version'])}).json()['plan_hash']
    decided = client.post(f"{BASE}/scenarios/{scenario['id']}/approvals", headers=KEY,
                          json={'decision': 'approve', 'plan_hash': plan_hash, 'reason': 'Board approved', 'accept_findings': True})
    assert decided.status_code == 201, decided.text
    return workflow['id'], scenario, plan_hash


def _transfer(client, workflow_id, key='xfer-0001-abcd', **headers):
    return client.post(f'{BASE}/transition-plans/{workflow_id}/transfers', headers={**KEY, 'Idempotency-Key': key, **headers})


def test_transfer_writes_with_if_match_and_reread_confirms(client, mods):
    _, writeback = mods
    workflow_id, scenario, plan_hash = _approved(client)
    response = _transfer(client, workflow_id)
    assert response.status_code == 201, response.text
    record = response.json()
    assert record['status'] == 'completed' and record['plan_hash'] == plan_hash
    assert [a['status'] for a in record['actions']] == ['verified', 'verified']
    assert all(a['receipt']['if_match'] and a['receipt']['reread_etag'] == a['receipt']['etag'] for a in record['actions'])
    item, _ = writeback.plm_get('https://plm.eif-dt.example/change/ECO-NB14-0031/affected-items/AI-1')
    assert item['effectivity']['SITE-AUS'] == scenario['effectivity_by_site']['SITE-AUS']
    assert item['disposition']['SITE-AUS']['plan_hash'] == plan_hash
    assert item['effectivity']['SITE-PEN'] == '2027-02-01'  # out of scope, untouched
    eco, _ = writeback.plm_get('https://plm.eif-dt.example/change/ECO-NB14-0031')
    assert eco['state'] == 'Released' and eco['released_plan'] == plan_hash
    executions = client.get(f'{BASE}/transition-plans/{workflow_id}/executions').json()
    assert executions['state'] == 'Released'
    assert all(r['in_plm'] and r['reconciled'] for r in executions['reconciliation'])
    assert executions['r09']['outcome'] == 'PASS'


def test_duplicate_request_returns_recorded_transfer_without_writing(client, mods):
    _, writeback = mods
    workflow_id, _, _ = _approved(client)
    first = _transfer(client, workflow_id).json()
    etag_before = writeback.plm_get('https://plm.eif-dt.example/change/ECO-NB14-0031')[1]
    again = _transfer(client, workflow_id)
    assert again.status_code == 200 and again.json()['duplicate'] is True
    assert again.json()['actions'] == first['actions']
    assert writeback.plm_get('https://plm.eif-dt.example/change/ECO-NB14-0031')[1] == etag_before
    other = _transfer(client, workflow_id, key='xfer-0002-zzzz')
    assert other.status_code == 409 and 'original key' in other.json()['detail']


def test_stale_etag_invalidates_approval_and_returns_to_snapshot(client, mods):
    workflow, writeback = mods
    workflow_id, scenario, _ = _approved(client)

    def concurrent_edit(action):  # someone edits the item between our read and our write
        store = writeback._load()
        store['resources'][action['uri']]['effectivity']['SITE-PEN'] = '2027-03-01'
        writeback._write(store)
    writeback.FAULTS['A1'] = concurrent_edit
    stale = _transfer(client, workflow_id)
    assert stale.status_code == 412 and '412 Precondition Failed' in stale.json()['detail']
    after = client.get(f'{BASE}/workflows/{workflow_id}').json()
    assert after['state'] == 'Snapshot'
    assert after['transfer']['status'] == 'invalidated' and after['transfer']['actions'][1]['status'] == 'not_started'
    r08 = next(r for r in client.get(f"{BASE}/scenarios/{scenario['id']}").json()['rules'] if r['rule'] == 'R08')
    assert r08['outcome'] == 'FAIL'
    eco, _ = writeback.plm_get('https://plm.eif-dt.example/change/ECO-NB14-0031')
    assert eco['state'] != 'Released'  # the dependent release never ran


def test_semantic_drift_blocks_write_back(client, mods):
    _, writeback = mods
    workflow_id, _, _ = _approved(client)
    store = writeback._load()
    store['resources']['https://plm.eif-dt.example/change/ECO-NB14-0031/affected-items/AI-1']['effectivity']['SITE-AUS'] = '2027-01-04'
    writeback._write(store)  # PLM changed after analysis; the If-Match would succeed on a fresh read, so drift must catch it
    drift = _transfer(client, workflow_id)
    assert drift.status_code == 412 and 'analyzed as' in drift.json()['detail']
    assert client.get(f'{BASE}/workflows/{workflow_id}').json()['state'] == 'Snapshot'


def test_partial_failure_stops_dependents_and_retry_never_repeats_applied_action(client, mods):
    workflow, writeback = mods
    workflow_id, _, plan_hash = _approved(client)
    writes = []
    real_put = writeback.plm_put

    def counting_put(uri, document, if_match):
        writes.append(uri)
        return real_put(uri, document, if_match)
    writeback.plm_put = counting_put
    try:
        def lost_response(action):  # the write lands but the response is lost
            real_put(action['uri'], writeback._apply(action, writeback.plm_get(action['uri'])[0]), writeback.plm_get(action['uri'])[1])
            raise ConnectionError('connection reset after write')
        writeback.FAULTS['A1'] = lost_response
        partial = _transfer(client, workflow_id)
        assert partial.status_code == 202
        body = partial.json()
        assert body['status'] == 'blocked' and [a['status'] for a in body['actions']] == ['unknown', 'not_started']
        blocked = client.get(f'{BASE}/workflows/{workflow_id}').json()
        assert blocked['state'] == 'Blocked' and blocked['blocked']['step'] == 'WriteBack'
        assert client.post(f'{BASE}/workflows/{workflow_id}/resume').status_code == 422  # agents cannot resume a write
        executions = client.get(f'{BASE}/transition-plans/{workflow_id}/executions').json()
        assert executions['reconciliation'][0]['in_plm'] is True and executions['reconciliation'][0]['reconciled'] is False
        assert executions['r09']['outcome'] == 'FAIL'
        writeback.FAULTS.clear()
        writes.clear()
        retried = _transfer(client, workflow_id)
        assert retried.status_code == 201, retried.text
        actions = retried.json()['actions']
        assert [a['status'] for a in actions] == ['verified', 'verified']
        assert 'not repeated' in actions[0]['receipt']['note']
        assert writes == ['https://plm.eif-dt.example/change/ECO-NB14-0031']  # only the release was written on retry
        assert retried.json()['attempts'] == 2
        final = client.get(f'{BASE}/transition-plans/{workflow_id}/executions').json()
        assert final['state'] == 'Released' and final['r09']['outcome'] == 'PASS'
    finally:
        writeback.plm_put = real_put


def test_transfer_guards(client, mods):
    workflow_id, _, _ = _approved(client)
    assert client.post(f'{BASE}/transition-plans/{workflow_id}/transfers', headers=KEY).status_code == 428
    assert _transfer(client, workflow_id, key='bad key!').status_code == 400
    assert _transfer(client, workflow_id, **{'X-EIF-Initiator': 'agent'}).status_code == 403
    assert client.post(f'{BASE}/transition-plans/{workflow_id}/transfers', headers={'X-Approval-Key': 'nope', 'Idempotency-Key': 'xfer-0001-abcd'}).status_code == 403
    unapproved = client.post(f'{BASE}/workflows', json={'change_order': 'ECO-NB14-0031', 'sites': ['SITE-AUS']}).json()
    assert _transfer(client, unapproved['id']).status_code == 409


def test_baseline_change_before_transfer_is_refused(client, mods, monkeypatch):
    workflow, _ = mods
    workflow_id, _, _ = _approved(client)
    monkeypatch.setattr(workflow, 'fingerprint', lambda: 'd' * 64)
    refused = _transfer(client, workflow_id)
    assert refused.status_code == 412
    assert client.get(f'{BASE}/workflows/{workflow_id}').json()['state'] == 'Snapshot'


def test_crashed_transfer_blocks_then_resumes_with_its_own_key(client, mods):
    """An unexpected failure mid-transfer blocks the run (outcome unknown). A different key is refused; the same key resumes."""
    workflow, writeback = mods
    workflow_id, _, _ = _approved(client)

    def crash(action):
        raise RuntimeError('process killed mid-transfer')
    writeback.FAULTS['A1'] = crash
    blocked = _transfer(client, workflow_id, key='xfer-0001-abcd')
    assert blocked.status_code == 202 and blocked.json()['status'] == 'blocked'
    assert blocked.json()['actions'][0]['status'] == 'unknown'
    writeback.FAULTS.clear()
    other = _transfer(client, workflow_id, key='xfer-0002-abcd')
    assert other.status_code == 409, other.text
    resumed = _transfer(client, workflow_id, key='xfer-0001-abcd')
    assert resumed.status_code == 201, resumed.text
    assert [a['status'] for a in resumed.json()['actions']] == ['verified', 'verified']
    assert client.get(f'{BASE}/transition-plans/{workflow_id}/executions').json()['state'] == 'Released'
