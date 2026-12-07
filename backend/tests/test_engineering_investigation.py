"""Engineering investigation (free text): draft validation, calculation from the user's analysis, and the API flow."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.engineering_investigation import draft as schema
from backend.engineering_investigation import routes, store
from backend.eif_platform.authorization import graph_read_identity
from backend.agentic_service import change_investigation as engine

DRAFT = {
    'change': {'id': 'CHG-USER-1', 'title': 'Bearing seat package'},
    'investigation': {'id': 'INV-USER-1', 'finding': 'Oversize seat; confirm by test.'},
    'impacted_items': [{'id': 'BRG-USER-1', 'label': 'Bearing 6206'}],
    'requirements': [{'id': 'REQ-TEMP', 'label': 'Temperature', 'limit': 80, 'operator': '<=', 'unit': 'degC'},
                     {'id': 'REQ-VIB', 'label': 'Vibration', 'limit': 2.8, 'operator': '<=', 'unit': 'mm/s RMS'}],
    'options': [
        {'id': 'OPT-HOT', 'label': 'Grease change', 'cost': 4, 'cost_unit': 'USD', 'lead_time': 3, 'lead_time_unit': 'day',
         'validation': {'temperature': 86, 'temperature_unit': 'degC', 'vibration': 3.4, 'vibration_unit': 'mm/s RMS'}},
        {'id': 'OPT-SEAT', 'label': 'Correct seat', 'cost': 8, 'cost_unit': 'USD', 'lead_time': 5, 'lead_time_unit': 'day',
         'validation': {'temperature': 76, 'temperature_unit': 'degC', 'vibration': 2.1, 'vibration_unit': 'mm/s RMS'}},
    ],
    'recommendation': {'option': 'OPT-SEAT', 'rationale': 'Only this option meets both requirements.'},
}


def test_reviewed_draft_is_calculated_and_the_engine_picks_the_passing_option():
    clean, problems = schema.normalize(DRAFT)
    assert problems == []
    result = engine.resolve('CHG-USER-1', schema.build_data(clean), evidence_mode='user-entered')
    assert result['engine_choice'] == 'OPT-SEAT'
    assert result['evidence_mode'] == 'user-entered'
    fails = {o['id']: o['failed'] for o in result['options']}
    assert fails['OPT-HOT'] == ['REQ-TEMP', 'REQ-VIB'] and fails['OPT-SEAT'] == []


def test_problems_block_confirmation_and_name_the_field():
    bad = {**DRAFT, 'requirements': [{'id': 'REQ-TEMP', 'limit': 'hot', 'operator': '~', 'unit': 'degC'}]}
    clean, problems = schema.normalize(bad)
    assert clean is None
    assert any('operator' in p for p in problems) and any('limit must be a number' in p for p in problems)


def test_duplicate_ids_are_refused():
    clash = {**DRAFT, 'impacted_items': [{'id': 'OPT-SEAT', 'label': 'x'}]}
    _, problems = schema.normalize(clash)
    assert any('used more than once' in p and 'OPT-SEAT' in p for p in problems)


def test_api_flow_extract_review_confirm_with_model_unavailable(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'PATH', tmp_path / 'analyses.json')

    async def down(*_args, **_kwargs):
        raise ConnectionError('offline')
    monkeypatch.setattr('backend.agentic_service.bounded_llm.llm_chat', down)
    app = FastAPI(); app.include_router(routes.router); app.dependency_overrides[graph_read_identity] = lambda: 'tester'
    client = TestClient(app)

    created = client.post('/api/v1/engineering-investigations/analyses', json={'text': 'The bearing overheated on lot 24-117 at 94 degC.'}).json()
    assert created['status'] == 'draft' and 'unavailable' in created['problems'][0]
    assert client.post(f"/api/v1/engineering-investigations/analyses/{created['id']}/confirm").status_code == 422

    saved = client.put(f"/api/v1/engineering-investigations/analyses/{created['id']}", json={'draft': DRAFT}).json()
    assert saved['problems'] == []
    confirmed = client.post(f"/api/v1/engineering-investigations/analyses/{created['id']}/confirm").json()
    assert confirmed['analysis']['status'] == 'confirmed' and confirmed['result']['engine_choice'] == 'OPT-SEAT'
    assert client.put(f"/api/v1/engineering-investigations/analyses/{created['id']}", json={'draft': DRAFT}).status_code == 409
    assert client.get(f"/api/v1/engineering-investigations/analyses/{created['id']}/result").json()['engine_choice'] == 'OPT-SEAT'
    rec = client.post(f"/api/v1/engineering-investigations/analyses/{created['id']}/recommendation").json()
    assert rec['accepted'] is False and rec['final'] == 'OPT-SEAT'


def test_saved_analysis_can_be_deleted_and_is_gone(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'PATH', tmp_path / 'analyses.json')

    async def down(*_args, **_kwargs):
        raise ConnectionError('offline')
    monkeypatch.setattr('backend.agentic_service.bounded_llm.llm_chat', down)
    app = FastAPI(); app.include_router(routes.router); app.dependency_overrides[graph_read_identity] = lambda: 'tester'
    client = TestClient(app)
    base = '/api/v1/engineering-investigations/analyses'

    created = client.post(base, json={'text': 'The bearing overheated on lot 24-117 at 94 degC.'}).json()
    assert client.delete(f"{base}/{created['id']}").json() == {'deleted': created['id']}
    assert client.get(f"{base}/{created['id']}").status_code == 404
    assert client.get(base).json()['items'] == []
    assert client.delete(f"{base}/{created['id']}").status_code == 404


def test_engineering_decision_needs_confirmation_a_listed_option_and_is_recorded_once(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'PATH', tmp_path / 'analyses.json')

    async def down(*_args, **_kwargs):
        raise ConnectionError('offline')
    monkeypatch.setattr('backend.agentic_service.bounded_llm.llm_chat', down)
    app = FastAPI(); app.include_router(routes.router); app.dependency_overrides[graph_read_identity] = lambda: 'tester'
    client = TestClient(app)
    base = '/api/v1/engineering-investigations/analyses'

    created = client.post(base, json={'text': 'The bearing overheated on lot 24-117 at 94 degC.'}).json()
    url = f"{base}/{created['id']}/decision"
    assert client.post(url, json={'option': 'OPT-SEAT'}).status_code == 409
    client.put(f"{base}/{created['id']}", json={'draft': DRAFT})
    client.post(f"{base}/{created['id']}/confirm")
    assert client.post(url, json={'option': 'OPT-MISSING'}).status_code == 422
    recorded = client.post(url, json={'option': 'OPT-SEAT', 'rationale': 'Meets both requirements.'})
    assert recorded.status_code == 200
    assert recorded.json()['decision']['option'] == 'OPT-SEAT' and recorded.json()['decision']['decided_by'] == 'tester'
    assert client.post(url, json={'option': 'OPT-HOT'}).status_code == 409
