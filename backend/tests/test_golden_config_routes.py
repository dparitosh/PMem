"""The golden configuration workbench serves the OEM NPI module inside EIF."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.agentic_service import golden_config_routes as routes
from backend.eif_platform.authorization import graph_read_identity


@pytest.fixture
def client():
    app = FastAPI(); app.include_router(routes.router)
    app.dependency_overrides[graph_read_identity] = lambda: 'tester'
    return TestClient(app)


def test_golden_baseline_assesses_with_a_gate_recommendation(client):
    model = client.get('/api/v1/golden-config/model').json()
    platform = model['platforms'][0]; golden = platform['golden'][0]
    result = client.post('/api/v1/golden-config/assessments', json={'platform': platform['id'], 'market': golden['market'], 'selection': golden['selection']}).json()
    assert result['assessment']['recommendation']['recommendation'] in {'GO', 'NO_GO', 'CONDITIONAL_GO', 'INSUFFICIENT_EVIDENCE'}
    assert result['assessment']['findings']


def test_rejects_unknown_platform_and_bad_body(client):
    assert client.post('/api/v1/golden-config/assessments', json={'platform': 'x', 'market': 'y', 'selection': []}).status_code == 422
    assert client.post('/api/v1/golden-config/assessments', json={'market': 'y'}).status_code == 422


def test_proposals_need_a_personal_key(client):
    assert client.post('/api/v1/golden-config/rule-proposals', json={'text': 'A rule in words'}).status_code == 401


def test_can_be_disabled_per_environment(client, monkeypatch):
    monkeypatch.setenv('COEM_WORKBENCH_ENABLED', 'false')
    assert client.get('/api/v1/golden-config/status').json() == {'enabled': False}
    assert client.get('/api/v1/golden-config/model').status_code == 404
