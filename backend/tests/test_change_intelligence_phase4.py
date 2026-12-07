"""Change intelligence Phase 4: durable resume, bounded retries, evidence citations and plan-hash invalidation."""
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from backend.agentic_service import change_intelligence_routes as routes
from backend.eif_platform.authorization import graph_read_identity

BASE = '/api/v1/change-intelligence'


@pytest.fixture
def wf(tmp_path, monkeypatch):
    routes._module()
    from computer_oem_npi import change, change_workflow
    monkeypatch.setattr(change, 'STORE', tmp_path / 'change-intake.json')
    monkeypatch.setattr(change_workflow, '_sleep', lambda seconds: None)
    monkeypatch.setattr(change_workflow, 'FAULTS', {})
    return change_workflow


@pytest.fixture
def client(wf, monkeypatch):
    def verified(key, role):
        if key != 'ccb-key':
            raise HTTPException(403, 'invalid key')
        assert role == 'decision_reviewer'
        return 'CCB Member'
    monkeypatch.setattr(routes._viewer(), 'verified_member', verified)
    app = FastAPI(); app.include_router(routes.router)
    app.dependency_overrides[graph_read_identity] = lambda: 'analyst-1'
    return TestClient(app)


def _start(client):
    response = client.post(f'{BASE}/workflows', json={'change_order': 'ECO-NB14-0031', 'sites': ['SITE-AUS']})
    assert response.status_code == 201, response.text
    return response.json()


def _submitted(client):
    workflow = _start(client)
    assert workflow['state'] == 'AnalystReview'
    scenario = client.get(f"{BASE}/scenarios/{workflow['scenario']}").json()
    submission = client.post(f"{BASE}/scenarios/{scenario['id']}/submissions", json={}, headers={'If-Match': str(scenario['version'])})
    assert submission.status_code == 201, submission.text
    assert client.get(f"{BASE}/workflows/{workflow['id']}").json()['state'] == 'CCBReview'
    return workflow, scenario, submission.json()['plan_hash']


def _approve(client, scenario_id, plan_hash, **extra):
    body = {'decision': 'approve', 'plan_hash': plan_hash, 'reason': 'Board reviewed the cost and effectivity', 'accept_findings': True, **extra}
    return client.post(f'{BASE}/scenarios/{scenario_id}/approvals', json=body, headers={'X-Approval-Key': 'ccb-key'})


def test_state_machine_runs_with_checkpoints_and_bounded_conflict_revision(client, wf):
    workflow = _start(client)
    assert workflow['state'] == 'AnalystReview'
    path = [h['state'] for h in workflow['history'] if h['kind'] == 'transition']
    assert path == ['Snapshot', 'ImpactAnalysis', 'RiskAssessment', 'ScenarioSolve', 'ConflictReview', 'ScenarioSolve',
                    'ConflictReview', 'Validation', 'AnalystReview']
    assert workflow['revisions'] == 1  # optimized cutover 2027-02-08 falls after ECO-R2-0007's 2027-02-01 at AUS
    chosen = client.get(f"{BASE}/scenarios/{workflow['scenario']}").json()
    assert chosen['kind'] == 'fixed-date' and chosen['effectivity_by_site'] == {'SITE-AUS': '2027-01-18'}
    assert all(step['agent'] and 'completed_at' in step for step in workflow['steps'].values())
    assert workflow['steps']['ScenarioSolve']['attempts'] == 1  # attempts count per pass, not across revisions


def test_revision_limit_escalates_unresolved_conflict(client, wf, monkeypatch):
    monkeypatch.setattr(wf, 'MAX_REVISIONS', 0)
    workflow = _start(client)
    conflict = workflow['steps']['ConflictReview']['output']
    assert workflow['revisions'] == 0 and conflict['decision'] == 'unresolved'
    assert 'unresolved NPI change order conflict' in workflow['steps']['Validation']['output']['blockers']


def test_durable_resume_skips_completed_steps(client, wf):
    def crash():
        raise ValueError('solver host lost')
    wf.FAULTS['ScenarioSolve'] = crash
    blocked = _start(client)
    assert blocked['state'] == 'Blocked' and blocked['blocked']['step'] == 'ScenarioSolve'
    before = {k: v['attempts'] for k, v in blocked['steps'].items()}
    run = blocked['steps']['ImpactAnalysis']['output']['run']
    wf.FAULTS.clear()
    resumed = client.post(f"{BASE}/workflows/{blocked['id']}/resume").json()
    assert resumed['state'] == 'AnalystReview'
    for step in ('Intake', 'Snapshot', 'ImpactAnalysis', 'RiskAssessment'):
        assert resumed['steps'][step]['attempts'] == before[step] == 1  # not re-run after resume
    assert resumed['steps']['ImpactAnalysis']['output']['run'] == run
    assert any(h['kind'] == 'resume' for h in resumed['history'])
    # The persisted record is the source of truth, not the response.
    assert wf.get_workflow(blocked['id'])['state'] == 'AnalystReview'


def test_transient_failures_retry_with_backoff_then_succeed(client, wf, monkeypatch):
    calls, sleeps = [], []
    monkeypatch.setattr(wf, '_sleep', sleeps.append)

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise TimeoutError('MRP feed timed out')
    wf.FAULTS['ImpactAnalysis'] = flaky
    workflow = _start(client)
    assert workflow['state'] == 'AnalystReview'
    assert workflow['steps']['ImpactAnalysis']['attempts'] == 3
    assert sleeps == [wf.BACKOFF_SECONDS, wf.BACKOFF_SECONDS * 2]


def test_retries_are_bounded_and_escalate(client, wf):
    def down():
        raise ConnectionError('ERP unavailable')
    wf.FAULTS['Snapshot'] = down
    workflow = _start(client)
    assert workflow['state'] == 'Blocked'
    assert workflow['steps']['Snapshot']['attempts'] == wf.MAX_RETRIES + 1
    assert 'escalated to the analyst' in workflow['blocked']['reason']
    assert [h['kind'] for h in workflow['history']].count('retry') == wf.MAX_RETRIES


def test_briefing_claims_all_cite_existing_evidence(client):
    workflow = _start(client)
    brief = client.get(f"{BASE}/workflows/{workflow['id']}/briefing").json()
    ids = {e['id'] for e in brief['evidence']}
    assert brief['claims'] and all(c['evidence'] and set(c['evidence']) <= ids for c in brief['claims'])
    assert brief['narrative']['source'] == 'deterministic'
    assert any('ECO-R2-0007' in c['text'] for c in brief['claims'])


def _model(monkeypatch, reply):
    async def chat(system, prompt, max_tokens=1200):
        if isinstance(reply, Exception):
            raise reply
        return (reply(prompt) if callable(reply) else reply), {'provider': 'anthropic', 'name': 'test-model'}
    monkeypatch.setattr(routes, 'llm_chat', chat)


def test_llm_narrative_is_validated_and_offline_falls_back(client, wf, monkeypatch):
    workflow = _start(client)
    url = f"{BASE}/workflows/{workflow['id']}/briefing?narrate=true"
    _model(monkeypatch, ConnectionError('no model'))
    brief = client.get(url).json()
    assert brief['narrative']['source'] == 'deterministic' and 'unavailable' in brief['narrative']['llm_rejected'][0]
    _model(monkeypatch, 'The plan saves a million dollars [E99]. Everyone agrees.')
    brief = client.get(url).json()
    assert brief['narrative']['source'] == 'deterministic'
    assert any('E99' in p for p in brief['narrative']['llm_rejected'])
    _model(monkeypatch, 'The recommended plan cuts over at Austin on 18 January [E6]. Verification passed [evidence:E10].')
    brief = client.get(url).json()
    assert brief['narrative']['source'] == 'llm' and brief['narrative']['model']['name'] == 'test-model'
    assert brief['narrative']['text'] == 'The recommended plan cuts over at Austin on 18 January [E6]. Verification passed [E10].'


def test_briefing_carries_ontology_impact(client):
    workflow = _start(client)
    brief = client.get(f"{BASE}/workflows/{workflow['id']}/briefing").json()
    ontology = [e for e in brief['evidence'] if e['kind'] == 'ontology']
    assert ontology and 'product ontology' in ontology[0]['detail'] and 'structure path' in ontology[0]['detail']


def _options(client, workflow_id):
    import json as _json
    return {o['kind']: o['id'] for o in client.get(f"{BASE}/workflows/{workflow_id}").json()['steps']['ScenarioSolve']['output']['options']}


def test_recommendation_agent_is_gated(client, monkeypatch):
    import json as _json
    workflow = _start(client)
    options = _options(client, workflow['id'])
    url = f"{BASE}/workflows/{workflow['id']}/recommendation"
    # Picks the scenario conflict review set aside: refused, engine choice stands.
    _model(monkeypatch, _json.dumps({'scenario': options['optimized'], 'rationale': [{'text': 'Cheapest', 'evidence': ['E1']}]}))
    refused = client.post(url).json()
    assert refused['accepted'] is False and 'set aside by conflict review' in refused['problems'][0]
    assert refused['final'] == workflow['scenario']
    # Invented evidence: refused.
    _model(monkeypatch, _json.dumps({'scenario': options['use-up'], 'rationale': [{'text': 'Uses stock', 'evidence': ['E77']}]}))
    assert 'Unknown evidence: E77' in client.post(url).json()['problems']
    # Model offline: engine choice stands, reason recorded.
    _model(monkeypatch, ConnectionError('down'))
    offline = client.post(url).json()
    assert offline['accepted'] is False and 'unavailable' in offline['problems'][0]


def test_recommendation_agent_choice_is_used_when_valid(client, monkeypatch):
    import json as _json
    workflow = _start(client)
    options = _options(client, workflow['id'])
    pick = options['use-up'] if options['use-up'] != workflow['scenario'] else options['fixed-date']
    _model(monkeypatch, lambda prompt: 'Here is my proposal: ' + _json.dumps({'scenario': pick, 'rationale': [
        {'text': 'Consumes old stock before cutover', 'evidence': ['E1', 'E2']}, {'text': 'Avoids the competing ECO date', 'evidence': ['E3']}],
        'ccb_attention': ['R07 data freshness']}))
    record = client.post(f"{BASE}/workflows/{workflow['id']}/recommendation").json()
    assert record['accepted'] is True and record['final'] == pick and record['previous'] == workflow['scenario']
    assert record['model'] == {'provider': 'anthropic', 'name': 'test-model'} and record['ccb_attention'] == ['R07 data freshness']
    assert client.get(f"{BASE}/workflows/{workflow['id']}").json()['scenario'] == pick


def test_check_narrative_rejects_uncited_sentences(wf):
    assert wf.check_narrative('Costs are fine [E1]. This sentence has no citation at all.', {'E1'})
    assert not wf.check_narrative('Costs are fine [E1]. Verification passed [E2].', {'E1', 'E2'})


def test_ccb_refuses_agents_bad_keys_wrong_hash_and_unaccepted_findings(client):
    _, scenario, plan_hash = _submitted(client)
    url = f"{BASE}/scenarios/{scenario['id']}/approvals"
    body = {'decision': 'approve', 'plan_hash': plan_hash, 'reason': 'Looks right', 'accept_findings': True}
    assert client.post(url, json=body, headers={'X-Approval-Key': 'ccb-key', 'X-EIF-Initiator': 'agent'}).status_code == 403
    assert client.post(url, json=body, headers={'X-Approval-Key': 'wrong'}).status_code == 403
    assert client.post(url, json={**body, 'plan_hash': '0' * 64}, headers={'X-Approval-Key': 'ccb-key'}).status_code == 409
    refused = client.post(url, json={**body, 'accept_findings': False}, headers={'X-Approval-Key': 'ccb-key'})
    assert refused.status_code == 409 and 'R07' in refused.json()['detail']


def test_approval_binds_hash_and_override_invalidates_it(client):
    workflow, scenario, plan_hash = _submitted(client)
    approved = _approve(client, scenario['id'], plan_hash)
    assert approved.status_code == 201, approved.text
    assert approved.json()['reviewer'] == 'CCB Member' and approved.json()['plan_hash'] == plan_hash
    assert client.get(f"{BASE}/workflows/{workflow['id']}").json()['state'] == 'Approved'
    r08 = next(r for r in client.get(f"{BASE}/scenarios/{scenario['id']}").json()['rules'] if r['rule'] == 'R08')
    assert r08['outcome'] == 'PASS'
    assert client.post(f"{BASE}/workflows/{workflow['id']}/write-back-check").json()['ready'] is True
    # Any change after approval voids it (R08) and returns the workflow to analyst review.
    entry = scenario['entries'][0]
    changed = client.post(f"{BASE}/scenarios/{scenario['id']}/overrides", headers={'If-Match': str(scenario['version'])},
                          json={'reason': 'Planner moves cutover one week', 'changes': [{'site': entry['site'], 'item': entry['item'], 'cutover': '2027-01-25'}]})
    assert changed.status_code == 201, changed.text
    r08 = next(r for r in changed.json()['rules'] if r['rule'] == 'R08')
    assert r08['outcome'] == 'FAIL'
    assert client.get(f"{BASE}/workflows/{workflow['id']}").json()['state'] == 'AnalystReview'
    assert _approve(client, scenario['id'], plan_hash).status_code == 409  # nothing submitted any more


def test_changed_baseline_blocks_approval_and_returns_to_snapshot(client, wf, monkeypatch):
    workflow, scenario, plan_hash = _submitted(client)
    monkeypatch.setattr(wf, 'fingerprint', lambda: 'f' * 64)  # source data changed since the snapshot
    stale = _approve(client, scenario['id'], plan_hash)
    assert stale.status_code == 409 and 'Snapshot' in stale.json()['detail']
    after = client.get(f"{BASE}/workflows/{workflow['id']}").json()
    assert after['state'] == 'Snapshot' and 'ScenarioSolve' not in after['steps']
    resumed = client.post(f"{BASE}/workflows/{workflow['id']}/resume").json()
    assert resumed['state'] == 'AnalystReview' and resumed['steps']['Snapshot']['output']['fingerprint'] == 'f' * 64


def test_baseline_change_after_approval_blocks_write_back(client, wf, monkeypatch):
    workflow, scenario, plan_hash = _submitted(client)
    assert _approve(client, scenario['id'], plan_hash).status_code == 201
    monkeypatch.setattr(wf, 'fingerprint', lambda: 'e' * 64)
    check = client.post(f"{BASE}/workflows/{workflow['id']}/write-back-check").json()
    assert check == {'ready': False, 'state': 'Snapshot', 'reason': 'The baseline changed after approval; re-analysis and re-approval are required.'}
    r08 = next(r for r in client.get(f"{BASE}/scenarios/{scenario['id']}").json()['rules'] if r['rule'] == 'R08')
    assert r08['outcome'] == 'FAIL'


def test_reject_returns_to_analyst_review(client):
    workflow, scenario, plan_hash = _submitted(client)
    rejected = _approve(client, scenario['id'], plan_hash, decision='reject')
    assert rejected.status_code == 201 and rejected.json()['status'] == 'rejected'
    assert client.get(f"{BASE}/workflows/{workflow['id']}").json()['state'] == 'AnalystReview'


def test_unexpected_step_error_blocks_the_run_with_a_reason(client, wf, monkeypatch):
    """A bug in a step must not leave the run half-advanced: it blocks with a reason the analyst can read."""
    def broken(ds, workflow):
        raise TypeError('unexpected value')
    monkeypatch.setitem(wf.RUNNERS, 'Snapshot', broken)
    workflow = _start(client)
    assert workflow['state'] == 'Blocked'
    assert 'failed unexpectedly (TypeError)' in workflow['blocked']['reason']
    assert workflow['steps']['Snapshot']['attempts'] == 1


def test_all_scenarios_excluded_blocks_instead_of_looping(client, wf, monkeypatch):
    """When conflict review excludes every scenario, solving again must stop the run, not revise forever."""
    monkeypatch.setattr(wf, 'MAX_REVISIONS', 5)
    workflow = _start(client)
    stored = wf.get_workflow(workflow['id'])
    stored['excluded'] = list(stored['steps']['ScenarioSolve']['output']['scenarios'])
    stored['state'] = 'ScenarioSolve'
    stored['steps']['ScenarioSolve'].pop('completed_at', None)  # as a conflict revision does
    wf._put(stored)
    advanced = wf.advance(None, workflow['id'])
    assert advanced['state'] == 'Blocked'
    assert 'Every scenario was excluded' in advanced['blocked']['reason']
