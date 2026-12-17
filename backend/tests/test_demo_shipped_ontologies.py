"""Load-EIF-Demo: the shipped Decision ontology is registered once and sent for review."""
import importlib.util
import json
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location('demo_decision_ontology', ROOT / 'deploy/infra/windows/demo_decision_ontology.py')
demo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(demo)


def _client(stack, calls):
    def handler(request):
        calls.append((request.method, request.url.path, request.headers.get('authorization')))
        if request.url.path.endswith('/stack'):
            return httpx.Response(200, json=stack)
        if request.url.path.endswith('/register'):
            assert b'ceim-decision-v1.1.ttl' in request.content
            return httpx.Response(200, json={'ontology_id': 'ceim_decision_1_1_new'})
        if request.url.path.endswith('/transition'):
            assert json.loads(request.content)['target'] == 'in_review'
            return httpx.Response(200, json={'lifecycle_status': 'in_review'})
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_registers_and_requests_review_when_missing():
    calls = []
    result = demo.run('http://eif', 'read', 'write', _client({'layers': [{'ontologies': []}]}, calls))
    assert result == {'status': 'registered', 'ontology_id': 'ceim_decision_1_1_new', 'lifecycle': 'in_review'}
    assert [c[1] for c in calls] == ['/api/v1/ontologies/stack', '/api/v1/ontologies/register', '/api/v1/ontologies/ceim_decision_1_1_new/transition']
    assert calls[0][2] == 'Bearer read' and calls[1][2] == 'Bearer write'


def test_does_nothing_when_already_in_stack():
    calls = []
    stack = {'layers': [{'ontologies': [{'family': 'Decision ontology', 'ontology_id': 'ceim_decision_1_1_x', 'status': 'approved'}]}]}
    assert demo.run('http://eif', 'read', 'write', _client(stack, calls)) == {'status': 'present', 'ontology_id': 'ceim_decision_1_1_x', 'lifecycle': 'approved'}
    assert len(calls) == 1


def test_shipped_file_exists():
    assert demo.SOURCE.is_file()
