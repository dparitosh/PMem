"""Change intelligence Phase 1: one ECO and one supplier notice resolve to versioned affected items and site supply/demand."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.agentic_service import change_intelligence_routes as routes
from backend.eif_platform.authorization import graph_read_identity

BASE = '/api/v1/change-intelligence'


@pytest.fixture
def client(tmp_path, monkeypatch):
    routes._module()  # load the module before pointing its state file at the test folder
    from computer_oem_npi import change
    monkeypatch.setattr(change, 'STORE', tmp_path / 'change-intake.json')
    app = FastAPI(); app.include_router(routes.router)
    app.dependency_overrides[graph_read_identity] = lambda: 'tester'
    return TestClient(app)


def test_change_order_resolves_versions_where_used_and_site_balance(client):
    result = client.get(f'{BASE}/change-orders/ECO-NB14-0031').json()
    ssd = next(item for item in result['affected_items'] if item['id'] == 'AI-1')
    assert (ssd['old']['definition'], ssd['old']['revision'], ssd['new']['definition']) == ('ssd-1t', 'A', 'ssd-1t-c')
    assert {b['baseline'] for b in ssd['affected_baselines']} == {'GC-NB14-US', 'GC-R2-US'}
    assert 'The new revision has no approved source yet.' in ssd['warnings']
    austin = next(e for e in ssd['effectivity'] if e['site'] == 'SITE-AUS')
    assert austin['cutover_at'] == '2027-01-18T00:00:00-06:00'
    balance = austin['balance']
    assert balance['complete'] and balance['old_revision_excess_at_cutover'] == 300
    assert balance['new_revision_first_shortage_week'] == '2027-01-25'
    assert [po['id'] for po in balance['old_revision_orders_due_after_cutover']] == ['PO-AUS-77231']
    assert any('not counted again' in note for note in balance['notes'])  # WIP is never double counted


def test_missing_feed_is_unknown_not_zero(client):
    result = client.get(f'{BASE}/change-orders/ECO-NB14-0031').json()
    penang = next(e for i in result['affected_items'] if i['id'] == 'AI-1' for e in i['effectivity'] if e['site'] == 'SITE-PEN')
    assert penang['balance']['complete'] is False and penang['balance']['old_revision_excess_at_cutover'] is None
    assert result['complete'] is False and result['missing']


def test_firmware_is_not_stocked(client):
    result = client.get(f'{BASE}/change-orders/ECO-NB14-0031', params={'sites': 'SITE-AUS'}).json()
    bios = next(item for item in result['affected_items'] if item['id'] == 'AI-2')
    assert bios['stocked'] is False and bios['effectivity'][0]['balance'] is None and len(bios['effectivity']) == 1


def test_supplier_notice_links_change_and_site_exposure(client):
    result = client.get(f'{BASE}/risk-events/SN-2026-0412').json()
    assert result['change_orders'][0]['id'] == 'ECO-NB14-0031'
    austin = next(e for e in result['site_exposure'] if e['site'] == 'SITE-AUS')
    assert austin['cutover_after_last_time_buy'] is False and austin['complete'] is True


def test_event_intake_is_deduplicated_and_unknown_parts_stay_unresolved(client):
    event = {'kind': 'ProductChangeNotice', 'supplier': 'sup-delta', 'definition': 'bat-56', 'revision': 'A', 'effective_from': '2027-03-01'}
    first = client.post(f'{BASE}/risk-events', json=event)
    again = client.post(f'{BASE}/risk-events', json=event)
    assert first.status_code == 201 and again.status_code == 200 and again.json()['duplicate'] is True
    assert first.json()['event']['id'] == again.json()['event']['id']
    unknown = client.post(f'{BASE}/risk-events', json={**event, 'definition': 'no-such-part'}).json()['event']
    assert unknown['status'] == 'unresolved'
    assert client.get(f"{BASE}/risk-events/{unknown['id']}").json()['complete'] is False


def test_analysis_run_is_recorded_with_its_result(client):
    created = client.post(f'{BASE}/analysis-runs', json={'change_order': 'ECO-NB14-0031', 'sites': ['SITE-AUS']})
    assert created.status_code == 201
    run = created.json()
    assert run['state'] == 'completed' and run['complete'] is True
    impact = client.get(f"{BASE}/analysis-runs/{run['id']}/impact").json()
    assert impact['result_hash'] == run['result_hash'] and impact['truncated'] is False
    assert client.post(f'{BASE}/analysis-runs', json={}).status_code == 422
    assert client.get(f'{BASE}/analysis-runs').json()['items'][0]['id'] == run['id']
