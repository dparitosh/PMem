"""Change intelligence Phase 3: quantity conservation, cost reconciliation, infeasibility, gap acceptance and overrides."""
from decimal import Decimal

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
    app.dependency_overrides[graph_read_identity] = lambda: 'analyst-1'
    return TestClient(app)


def _run(client, sites):
    return client.post(f'{BASE}/analysis-runs', json={'change_order': 'ECO-NB14-0031', 'sites': sites}).json()['id']


def _solve(client, sites, **body):
    response = client.post(f"{BASE}/analysis-runs/{_run(client, sites)}/scenarios", json=body)
    assert response.status_code == 201, response.text
    return {s['kind']: s for s in response.json()['items']}


def test_quantity_conservation_every_scenario(client):
    for scenario in _solve(client, ['SITE-AUS']).values():
        plan = scenario['entries'][0]['plan']
        c = plan['conservation']
        assert c['balanced'] and c['dispositioned'] == c['pool']
        assert c['available'] == c['consumed'] + c['dispositioned']  # every unit consumed or dispositioned exactly once
        assert all(a['quantity'] >= 0 for a in plan['allocations'])


def test_cost_ledger_reconciles_and_sunk_cost_is_not_doubled(client):
    fixed = _solve(client, ['SITE-AUS'], kinds=['fixed-date'])['fixed-date']
    plan = fixed['entries'][0]['plan']
    assert sum(Decimal(line['amount']) for line in plan['ledger']) == Decimal(plan['cost_total']) == Decimal(fixed['cost_total']['amount'])
    assert fixed['cost_total']['currency'] == 'USD' and fixed['cost_total']['rate_version']
    actions = {(a['action'], a['quantity'], a['unit_rate']) for a in plan['allocations']}
    assert actions == {('cancel', 500, '3.10'), ('return', 300, '9.30')}  # cancel within window beats receiving; return within allowance
    assert not any(line['category'] == 'purchase' for line in plan['ledger'])


def test_optimized_is_cheapest_and_pareto_is_non_dominated(client):
    scenarios = _solve(client, ['SITE-AUS'])
    best = Decimal(scenarios['optimized']['cost_total']['amount'])
    assert all(best <= Decimal(s['cost_total']['amount']) for s in scenarios.values())
    assert scenarios['optimized']['solver_status'] == 'OPTIMAL' and Decimal(scenarios['optimized']['optimality_gap']) == 0
    pareto = scenarios['optimized']['entries'][0]['pareto']
    assert any(p['cutover'] == scenarios['optimized']['effectivity_by_site']['SITE-AUS'] for p in pareto)


def test_infeasible_site_lists_violated_constraints(client):
    scenario = _solve(client, ['SITE-PEN'], kinds=['optimized'])['optimized']
    assert scenario['solver_status'] == 'INFEASIBLE' and scenario['entries'][0]['plan'] is None
    assert any('no valid qualification for SITE-PEN' in v for v in scenario['violated_constraints'])
    blocked = client.post(f"{BASE}/scenarios/{scenario['id']}/submissions", json={}, headers={'If-Match': '1'})
    assert blocked.status_code == 409 and 'INFEASIBLE' in blocked.json()['detail']


def test_gap_acceptance_and_timeout(client, monkeypatch):
    bounded = _solve(client, ['SITE-AUS'], kinds=['optimized'], max_evaluations=3)['optimized']
    assert bounded['solver_status'] == 'FEASIBLE' and Decimal(bounded['optimality_gap']) > Decimal('0.02')
    over = client.post(f"{BASE}/scenarios/{bounded['id']}/submissions", json={'acknowledge_gap': True}, headers={'If-Match': '1'})
    assert over.status_code == 409 and 'exceeds' in over.json()['detail']
    from computer_oem_npi import change_solver
    monkeypatch.setattr(change_solver, 'MAX_GAP', Decimal('1'))
    unacknowledged = client.post(f"{BASE}/scenarios/{bounded['id']}/submissions", json={}, headers={'If-Match': '1'})
    assert unacknowledged.status_code == 409 and 'Acknowledge' in unacknowledged.json()['detail']
    accepted = client.post(f"{BASE}/scenarios/{bounded['id']}/submissions", json={'acknowledge_gap': True}, headers={'If-Match': '1'})
    assert accepted.status_code == 201 and accepted.json()['gap_acknowledged'] is True
    timeout = _solve(client, ['SITE-AUS'], kinds=['optimized'], max_evaluations=0)['optimized']
    assert timeout['solver_status'] == 'TIMEOUT_NO_SOLUTION'
    assert client.post(f"{BASE}/scenarios/{timeout['id']}/submissions", json={}, headers={'If-Match': '1'}).status_code == 409


def test_override_is_validated_recomputed_and_invalidates_submission(client):
    fixed = _solve(client, ['SITE-AUS'], kinds=['fixed-date'])['fixed-date']
    sid = fixed['id']
    submitted = client.post(f'{BASE}/scenarios/{sid}/submissions', json={}, headers={'If-Match': '1'})
    assert submitted.status_code == 201 and len(submitted.json()['plan_hash']) == 64
    bucket = 'on-hand at cutover (SITE-AUS)'
    assert client.post(f'{BASE}/scenarios/{sid}/overrides', json={'reason': 'Keep stock for service', 'changes': [{'site': 'SITE-AUS', 'allocations': [{'bucket': bucket, 'action': 'scrap', 'quantity': 299}]}]},
                       headers={'If-Match': '1'}).status_code == 422  # must total the pool
    assert client.post(f'{BASE}/scenarios/{sid}/overrides', json={'reason': 'Use as is', 'changes': [{'site': 'SITE-AUS', 'allocations': [{'bucket': bucket, 'action': 'use_as_is', 'quantity': 300}]}]},
                       headers={'If-Match': '1'}).status_code == 422  # R03: no engineering authorization
    assert client.post(f'{BASE}/scenarios/{sid}/overrides', json={'reason': 'x' * 6, 'changes': [{'site': 'SITE-AUS', 'cutover': '2027-01-25'}]}).status_code == 428
    changed = client.post(f'{BASE}/scenarios/{sid}/overrides', json={'reason': 'Scrap instead of return; supplier refuses restock', 'changes': [{'site': 'SITE-AUS', 'allocations': [{'bucket': bucket, 'action': 'scrap', 'quantity': 300}]}]},
                          headers={'If-Match': '1'})
    assert changed.status_code == 201, changed.text
    v2 = changed.json()
    assert v2['version'] == 2 and changed.headers['ETag'] == '"2"' and v2['kind'] == 'analyst-defined'
    assert Decimal(v2['cost_total']['amount']) == Decimal(fixed['cost_total']['amount']) + 300 * (Decimal('58.00') - Decimal('9.30'))
    assert v2['submissions'][0]['status'] == 'invalidated' and v2['overrides'][0]['actor'] == 'analyst-1'
    assert {r['rule']: r['outcome'] for r in v2['rules']} == {'R02': 'PASS', 'R03': 'PASS', 'R06': 'PASS', 'R08': 'NOT_YET_APPLICABLE'}
    stale = client.post(f'{BASE}/scenarios/{sid}/overrides', json={'reason': 'Second change', 'changes': [{'site': 'SITE-AUS', 'cutover': '2027-01-25'}]}, headers={'If-Match': '1'})
    assert stale.status_code == 412
    resubmitted = client.post(f'{BASE}/scenarios/{sid}/submissions', json={}, headers={'If-Match': '2'}).json()
    assert resubmitted['plan_hash'] != submitted.json()['plan_hash']



def test_browser_preflight_allows_version_and_approval_headers():
    from starlette.middleware.cors import CORSMiddleware
    from backend.agentic_service.app import app
    cors = next(m for m in app.user_middleware if m.cls is CORSMiddleware)
    allowed = {h.lower() for h in cors.kwargs['allow_headers']}
    assert {'if-match', 'x-approval-key', 'idempotency-key'} <= allowed
    assert 'etag' in {h.lower() for h in cors.kwargs['expose_headers']}
