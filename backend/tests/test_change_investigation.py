"""Change impact for ontology-described engineering investigations (generic adapter)."""
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.agentic_service import change_investigation as ci
from backend.agentic_service import change_intelligence_routes as routes
from backend.eif_platform.authorization import graph_read_identity


def test_bearing_scenario_resolves_from_ontology_links():
    result = ci.resolve('CHG-INV-031')
    assert result['engine_choice'] == 'OPT-B' and result['recorded_decision']['option'] == 'OPT-B'
    fails = {o['id']: set(o['failed']) for o in result['options']}
    assert fails['OPT-A'] == {'REQ-ENVELOPE-001', 'REQ-TEMP-001', 'REQ-VIB-001'}
    assert fails['OPT-C'] == {'REQ-SPEED-001'} and fails['OPT-D'] == {'REQ-TEMP-001', 'REQ-VIB-001'} and not fails['OPT-B']
    bearing = next(i for i in result['affected_items'] if i['id'] == 'BRG-6206-CN-A')
    assert bearing['change_type'] == 'replace' and bearing['new']['definition'] == 'BRG-6206-C3-B'
    assert bearing['affected_baselines'] == [{'baseline': 'CFG-IM1500-B', 'revision': 'B'}]
    outcomes = {r['rule']: r['outcome'] for r in result['rules']['rules']}
    assert outcomes['B02'] == 'FAIL' and outcomes['B04'] == 'PASS' and outcomes['B05'] == 'PASS'
    assert all(r['category'] for r in result['rules']['rules'])


def test_another_vocabulary_works_through_predicate_mapping(tmp_path, monkeypatch):
    ns = 'https://example.org/other/'
    record = lambda rid, cls, **props: {'id': rid, 'label': rid, 'classes': [ns + cls], 'properties': {ns + k: {'value': v} for k, v in props.items()}}
    link = lambda a, p, b: {'from': a, 'predicate': ns + p, 'to': b}
    scenario = {'assessment_date': '2027-01-01', 'records': [
        record('CN-9', 'Change', status='Open'), record('VALVE-1', 'Part', revision='C'), record('PUMP-1', 'Product', revision='C'),
        record('CASE-9', 'Document', finding='Seal leak'), record('FIX-1', 'Document', estimatedIncrementalCost='5'), record('FIX-2', 'Document', estimatedIncrementalCost='3'),
        record('T-1', 'Test', pressure='12', pressure_unit='bar'), record('T-2', 'Test', pressure='9', pressure_unit='bar'),
        record('REQ-P', 'Requirement', limit='10', operator='>=', unit='bar')],
        'links': [link('CN-9', 'affects', 'VALVE-1'), link('PUMP-1', 'hasPart', 'VALVE-1'), link('PUMP-1', 'hasRequirement', 'REQ-P'),
                  link('CASE-9', 'considersAlternative', 'FIX-1'), link('CASE-9', 'considersAlternative', 'FIX-2'),
                  link('FIX-1', 'verifiedBy', 'T-1'), link('FIX-2', 'verifiedBy', 'T-2')]}
    path = tmp_path / 'scenario.json'
    path.write_text(json.dumps(scenario), encoding='utf-8')
    monkeypatch.setenv('CI_INVESTIGATION_SCENARIO', str(path)); monkeypatch.delenv('CI_INVESTIGATION_SCENARIO_DIR')
    monkeypatch.setenv('CI_INVESTIGATION_PREDICATES', json.dumps({'impacts': 'affects'}))
    assert ci.catalog()['change_orders'][0]['id'] == 'CN-9'
    result = ci.resolve('CN-9')
    assert result['engine_choice'] == 'FIX-1'  # FIX-2 is cheaper but fails the 10 bar requirement
    assert {o['id']: o['passes'] for o in result['options']} == {'FIX-1': True, 'FIX-2': False}
    assert result['affected_items'][0]['where_used'][0]['platform'] == 'PUMP-1'


def test_recommendation_gate_rejects_failing_or_uncited_picks():
    context = ci.recommendation_context(ci.resolve('CHG-INV-031'))
    bad = ci.apply_recommendation(context, {'option': 'OPT-C', 'rationale': [{'text': 'cheapest', 'evidence': ['E1']}]}, {}, None)
    assert not bad['accepted'] and bad['final'] == 'OPT-B'
    uncited = ci.apply_recommendation(context, {'option': 'OPT-B', 'rationale': [{'text': 'best', 'evidence': ['E999']}]}, {}, None)
    assert not uncited['accepted']
    assessed = [{'option': o, 'assessment': f'{o} assessed', 'evidence': ['E1']} for o in context['options']]
    good = ci.apply_recommendation(context, {'option': 'OPT-B', 'rationale': [{'text': 'meets all', 'evidence': ['E1']}], 'assessments': assessed}, {}, None)
    assert good['accepted'] and good['agrees_with_engine'] and [a['option'] for a in good['assessments']] == context['options']
    missing = ci.apply_recommendation(context, {'option': 'OPT-B', 'rationale': [{'text': 'meets all', 'evidence': ['E1']}], 'assessments': assessed[:1]}, {}, None)
    assert not missing['accepted'] and 'assessment' in missing['problems'][0]


def test_mapping_profile_suggest_propose_approve_and_use(tmp_path, monkeypatch):
    from backend.agentic_service import change_profile as cp
    monkeypatch.setenv('CI_PROFILE_STORE', str(tmp_path / 'profiles.json'))
    ns = 'https://example.org/other/'
    record = lambda rid, cls, **props: {'id': rid, 'label': rid, 'classes': [ns + cls], 'properties': {ns + k: {'value': v} for k, v in props.items()}}
    link = lambda a, p, b: {'from': a, 'predicate': ns + p, 'to': b}
    scenario = {'assessment_date': '2027-01-01', 'records': [
        record('CN-9', 'Change'), record('VALVE-1', 'Part'), record('PUMP-1', 'Product'), record('CASE-9', 'Document'),
        record('FIX-1', 'Document', estimatedIncrementalCost='5'), record('T-1', 'Test', pressure='12', pressure_unit='bar'),
        record('REQ-P', 'Requirement', limit='10', operator='>=', unit='bar')],
        'links': [link('CN-9', 'affects', 'VALVE-1'), link('PUMP-1', 'hasComponent', 'VALVE-1'), link('PUMP-1', 'hasRequirement', 'REQ-P'),
                  link('CASE-9', 'hasOption', 'FIX-1'), link('FIX-1', 'validatedBy', 'T-1')]}
    path = tmp_path / 'scenario.json'
    path.write_text(json.dumps(scenario), encoding='utf-8')
    monkeypatch.setenv('CI_INVESTIGATION_SCENARIO', str(path)); monkeypatch.delenv('CI_INVESTIGATION_SCENARIO_DIR')
    monkeypatch.delenv('CI_INVESTIGATION_PREDICATES', raising=False)
    data = ci.scenario()
    suggestion = cp.suggest(data['links'], data['records'])
    assert suggestion['predicates']['impacts'] == 'affects' and suggestion['predicates']['considersAlternative'] == 'hasOption'
    assert suggestion['predicates']['verifiedBy'] == 'validatedBy' and suggestion['predicates']['hasPart'] == 'hasComponent'
    assert suggestion['checks'] == {'REQ-P': 'pressure'} and suggestion['basis']['impacts']['example'] == 'CN-9 → affects → VALVE-1'
    assert ci.catalog()['change_orders'] == []  # without an approved profile the vocabulary is not understood
    profile = cp.propose(suggestion['predicates'], suggestion['checks'], 'analyst', suggestion['basis'], 'mapping agent (rules)', 'scenario.json')
    import pytest
    with pytest.raises(ValueError):
        cp.decide(profile['id'], True, 'Analyst', 'self approval')
    cp.decide(profile['id'], True, 'Data Steward', 'Checked against the vocabulary')
    assert ci.catalog()['change_orders'][0]['id'] == 'CN-9'
    result = ci.resolve('CN-9')
    assert result['mapping_profile']['id'] == profile['id'] and result['engine_choice'] == 'FIX-1'
    second = cp.propose({'impacts': 'affects'}, {}, 'analyst', {}, 'graph analyst', 'scenario.json')
    cp.decide(second['id'], True, 'Data Steward', 'narrower')
    assert {p['id']: p['status'] for p in cp.profiles()}[profile['id']] == 'superseded'


def test_routes_with_model_unavailable(monkeypatch):
    async def down(*_args, **_kwargs):
        raise ConnectionError('offline')
    monkeypatch.setattr(routes, 'llm_chat', down)
    app = FastAPI(); app.include_router(routes.router); app.dependency_overrides[graph_read_identity] = lambda: 'tester'
    client = TestClient(app)
    assert client.get('/api/v1/change-intelligence/investigations/NOPE').status_code == 404
    response = client.post('/api/v1/change-intelligence/investigations/CHG-INV-031/recommendation').json()
    assert response['accepted'] is False and response['final'] == 'OPT-B'


def test_rejected_recommendation_logs_the_reply_and_failed_check(monkeypatch, caplog):
    reply = '{"option": "OPT-B", "rationale": [{"text": "meets all", "evidence": ["E1"]}], "assessments": []}'
    async def answer(*_args, **_kwargs):
        return reply, {'provider': 'test'}
    monkeypatch.setattr(routes, 'llm_chat', answer)
    app = FastAPI(); app.include_router(routes.router); app.dependency_overrides[graph_read_identity] = lambda: 'tester'
    with caplog.at_level('WARNING', logger=routes.logger.name):
        response = TestClient(app).post('/api/v1/change-intelligence/investigations/CHG-INV-031/recommendation').json()
    assert response['accepted'] is False
    assert 'Every option needs an assessment' in caplog.text and 'Missing: OPT-A' in caplog.text
    assert reply in caplog.text


def test_recommendation_prompt_asks_for_an_assessment_per_option(monkeypatch):
    seen = {}
    async def answer(system, *_args, **_kwargs):
        seen['system'] = system
        return '{"option": "OPT-B", "rationale": [], "assessments": []}', {'provider': 'test'}
    monkeypatch.setattr(routes, 'llm_chat', answer)
    app = FastAPI(); app.include_router(routes.router); app.dependency_overrides[graph_read_identity] = lambda: 'tester'
    TestClient(app).post('/api/v1/change-intelligence/investigations/CHG-INV-031/recommendation')
    # Each option is spelled out: a small model otherwise assesses only the option it picks.
    options = ci.recommendation_context(ci.resolve('CHG-INV-031'))['options']
    assert len(options) > 1 and all(f'{{"option": "{option}", "assessment"' in seen['system'] for option in options)


def _catalog(monkeypatch, quality=lambda: {'records': []}, changes=lambda: []):
    from backend.agentic_service import change_workspace, memory_insights
    monkeypatch.setattr(memory_insights, 'read', quality)
    monkeypatch.setattr(change_workspace, 'changes', changes)
    app = FastAPI(); app.include_router(routes.router); app.dependency_overrides[graph_read_identity] = lambda: 'tester'
    return TestClient(app).get('/api/v1/change-intelligence/investigations').json()


def _down():
    raise RuntimeError('secret-host')


def test_catalog_lists_windchill_changes_and_quality_records_next_to_the_graph(monkeypatch):
    row = {'kind': 'CAPA', 'number': '17', 'title': 'Fit loss', 'state': 'Plan', 'parts': ['SHAFT'], 'causes': [{}, {}], 'actions': [{}], 'updated_at': '2026-12-12'}
    change = {'number': '10018', 'title': 'Recalibrate', 'windchill_state': 'Open', 'affected_parts': ['SHAFT'], 'attachments': ['10018-v1.pdf'],
              'decision': {'disposition': 'needs_evidence'}, 'decided_at': '2026-12-11'}
    body = _catalog(monkeypatch, lambda: {'records': [row, {**row, 'number': '18', 'causes': []}]},
                    lambda: [change, {**change, 'number': '10019', 'decided_at': '2026-12-12'}, {**change, 'number': '10020', 'decision': None}])
    assert [(r['number'], r['causes'], r['options']) for r in body['quality_records']] == [('17', 2, 1)]  # nothing to open without causes
    assert [r['number'] for r in body['windchill_changes']] == ['10019', '10018']  # decided only, latest first
    assert body['windchill_changes'][0]['disposition'] == 'needs evidence' and body['change_orders'] and body['problems'] == []


def test_one_unreadable_source_is_named_and_the_others_stay_listed(monkeypatch):
    body = _catalog(monkeypatch, _down)
    assert body['change_orders'] and body['quality_records'] == []
    assert len(body['problems']) == 1 and 'quality records could not be read' in body['problems'][0] and 'secret-host' not in str(body)


# ------------------------------------------------------------------ investigations from the published graph

VOCABULARY = 'https://customer.example/vocabulary/'


def _graph_rows(data, scope='CASE-1'):
    """The engine's records as the publication stores them: IRIs, typed resources and literal properties."""
    iri = {rid: f'https://customer.example/data/{n}' for n, rid in enumerate(data['records'])}
    literal = lambda value: [{'value': value, 'datatype': None, 'language': None}]
    nodes = [{'iri': iri[rid], 'label': rec['label'], 'types': ['http://www.w3.org/2002/07/owl#NamedIndividual', VOCABULARY + rec['class']],
              'properties': json.dumps({VOCABULARY + 'externalId': literal(f'{scope}:{rid}'),
                                        **{VOCABULARY + k: literal(v) for k, v in rec.items() if k not in ('id', 'label', 'class')}})}
             for rid, rec in data['records'].items()]
    links = [{'source': iri[a], 'predicate': VOCABULARY + p, 'target': iri[b]} for a, p, b in data['links']]
    return nodes + [{'iri': VOCABULARY + 'Part', 'label': 'Part', 'types': ['http://www.w3.org/2002/07/owl#Class'], 'properties': '{}'}], links


def test_graph_records_give_the_same_analysis_as_the_source_they_were_published_from():
    from backend.agentic_service import investigation_graph
    source = ci.dataset_for('CHG-INV-031')
    data = investigation_graph.build(*_graph_rows(source), 'customer-ontology', '2026-12-10T00:00:00Z')
    assert set(data['records']) == set(source['records'])
    expected, actual = ci.resolve('CHG-INV-031', source), ci.resolve('CHG-INV-031', data)
    assert actual['engine_choice'] == expected['engine_choice'] and actual['recorded_decision'] == expected['recorded_decision']
    by_id = lambda result: {o['id']: (o['cost'], o['passes'], o['failed']) for o in result['options']}
    assert by_id(actual) == by_id(expected)
    assert {r['rule']: r['outcome'] for r in actual['rules']['rules']} == {r['rule']: r['outcome'] for r in expected['rules']['rules']}


def test_ids_that_become_ambiguous_without_their_scope_keep_it():
    from backend.agentic_service import investigation_graph
    node = lambda n, external: {'iri': f'https://x/{n}', 'label': external, 'types': [VOCABULARY + 'Part'],
                                'properties': {VOCABULARY + 'externalId': [{'value': external}]}}
    data = investigation_graph.build([node(1, 'A:P-1'), node(2, 'B:P-1'), node(3, 'A:P-2')], [], 'o', '')
    assert set(data['records']) == {'A:P-1', 'B:P-1', 'P-2'}


def test_without_a_configured_file_the_graph_is_the_source_and_an_outage_is_not_an_unknown_case(monkeypatch):
    from backend.agentic_service import investigation_graph
    monkeypatch.delenv('CI_INVESTIGATION_SCENARIO'); monkeypatch.delenv('CI_INVESTIGATION_SCENARIO_DIR')
    source = {'records': {'CHG-9': {'id': 'CHG-9', 'label': 'Customer change', 'class': 'Change'}, 'P': {'id': 'P', 'label': 'P', 'class': 'Part'}},
              'links': [('CHG-9', 'impacts', 'P')], 'as_of': '2026-12-12'}
    monkeypatch.setattr(investigation_graph, 'datasets', lambda roles: [source])
    assert [c['id'] for c in ci.catalog()['change_orders']] == ['CHG-9'] and ci.catalog()['change_orders'][0]['evidence_mode'] == 'recorded'
    assert ci.resolve('CHG-9')['evidence_mode'] == 'recorded'
    app = FastAPI(); app.include_router(routes.router); app.dependency_overrides[graph_read_identity] = lambda: 'tester'
    client = TestClient(app)
    assert client.get('/api/v1/change-intelligence/investigations/CHG-INV-031').status_code == 404  # nothing is built in
    monkeypatch.setattr(investigation_graph, 'datasets', lambda roles: _down())
    response = client.get('/api/v1/change-intelligence/investigations/CHG-9')
    assert response.status_code == 503 and 'secret-host' not in response.text
