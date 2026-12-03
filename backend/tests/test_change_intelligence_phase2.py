"""Change intelligence Phase 2: where-used paths, rules R01-R11, risk dimensions; missing data blocks completeness."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.agentic_service import change_intelligence_routes as routes
from backend.eif_platform.authorization import graph_read_identity

BASE = '/api/v1/change-intelligence'


@pytest.fixture
def client(tmp_path, monkeypatch):
    routes._module()
    from computer_oem_npi import change
    monkeypatch.setattr(change, 'STORE', tmp_path / 'change-intake.json')
    app = FastAPI(); app.include_router(routes.router)
    app.dependency_overrides[graph_read_identity] = lambda: 'tester'
    return TestClient(app)


def _path(path):
    return ' > '.join(step['id'] for step in path)


def test_where_used_fixture_paths_through_effective_occurrences(client):
    result = client.get(f'{BASE}/where-used', params={'definition': 'nand-tlc-512', 'revision': 'B'}).json()
    assert sorted(_path(p) for p in result['paths']) == [
        'nand-tlc-512 > ssd-1t > nb-ssd-1t > GC-NB14-US',
        'nand-tlc-512 > ssd-1t > r2-boot-1t > GC-R2-US',
        'nand-tlc-512 > ssd-1t-c > nb-ssd-1t-c',
        'nand-tlc-512 > ssd-1t-c > r2-boot-1t-c',
        'nand-tlc-512 > ssd-512 > nb-ssd-512',
    ]
    assert result['truncated'] is False and result['complete'] is True
    assert result['paths'][0][0]['via'] == 'OCC-101'  # the BOM occurrence, not just the item


def test_expired_occurrence_and_paging_and_depth(client):
    assert client.get(f'{BASE}/where-used', params={'definition': 'nand-tlc-256', 'revision': 'A'}).json()['total'] == 0
    assert client.get(f'{BASE}/where-used', params={'definition': 'nand-tlc-256', 'revision': 'A', 'as_of': '2025-03-01'}).json()['total'] == 2
    page = client.get(f'{BASE}/where-used', params={'definition': 'nand-tlc-512', 'revision': 'B', 'limit': 2}).json()
    assert len(page['paths']) == 2 and page['total'] == 5 and page['truncated'] is True
    from computer_oem_npi import change, change_analysis
    ds, _ = routes._module()
    shallow = change_analysis.where_used(ds, change.load_data(), 'nand-tlc-512', 'B', '2026-12-03', max_depth=0)
    assert shallow['truncated'] is True and shallow['complete'] is False  # a truncated result is never complete


def test_rules_block_release_with_evidence(client):
    rules = {r['rule']: r for r in client.get(f'{BASE}/change-orders/ECO-NB14-0031').json()['rules']['rules']}
    assert len(rules) == 11
    assert rules['R01']['outcome'] == 'PASS'
    assert rules['R05']['outcome'] == 'FAIL' and 'ECO-R2-0007' in rules['R05']['evidence'][0]
    assert rules['R07']['outcome'] == 'FAIL' and any('sup-gamma has not responded' in e for e in rules['R07']['evidence'])
    assert rules['R10']['outcome'] == 'FAIL' and 'delivery' in rules['R10']['evidence'][0]
    assert rules['R11']['outcome'] == 'FAIL' and 'SITE-PEN' in rules['R11']['evidence'][0]
    assert {r for r, v in rules.items() if v['outcome'] == 'NOT_YET_APPLICABLE'} == {'R02', 'R03', 'R06', 'R08', 'R09'}
    assert client.get(f'{BASE}/change-orders/ECO-NB14-0031').json()['rules']['release_recommendation'] == 'BLOCKED'


def test_risk_dimensions_are_separate_with_confidence_and_no_combined_score(client):
    risk = client.get(f'{BASE}/risk-assessments', params={'definition': 'ssd-1t-c', 'revision': 'A'}).json()
    assert risk['combined_score'] is None and risk['complete'] is False
    dims = {d['dimension']: d for d in risk['assessments'][0]['dimensions']}
    assert dims['delivery']['status'] == 'stale' and dims['quality']['confidence'] == 0.75
    assert dims['compliance']['status'] == 'no_evidence' and dims['compliance']['level'] is None  # unknown, not low
    assert dims['subtier_concentration']['level'] == 'high'  # shares the NAND with the part it replaces


def test_time_to_survive_against_time_to_recover(client):
    item = client.get(f'{BASE}/change-orders/ECO-NB14-0031').json()['affected_items'][0]
    austin = next(r for r in item['risk']['time_to_survive'] if r['site'] == 'SITE-AUS')
    assert (austin['part'], austin['weeks'], austin['time_to_recover_weeks'], austin['gap_weeks']) == ('ssd-1t', 6, 10, 4)
    penang = next(r for r in item['risk']['time_to_survive'] if r['site'] == 'SITE-PEN')
    assert penang['weeks'] is None and penang['gap_weeks'] is None


def test_subtier_notice_reaches_components_once(client):
    result = client.get(f'{BASE}/risk-events/SN-2026-0499').json()
    assert [p['definition'] for p in result['affected_parts']] == ['ssd-1t', 'ssd-1t-c', 'ssd-512']
    assert {b['baseline'] for b in result['affected_baselines']} == {'GC-NB14-US', 'GC-R2-US'}
    assert {r['part'] for r in result['risk']['time_to_survive']} == {'ssd-1t'}
    assert result['complete'] is False
