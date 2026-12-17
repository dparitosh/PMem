"""Load-EIF-Demo: the ontologies shipped with EIF (Decision, QIF) are registered once each and sent for review."""
import importlib.util
import json
from pathlib import Path

import httpx
import rdflib

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location('demo_shipped_ontologies', ROOT / 'deploy/infra/windows/demo_shipped_ontologies.py')
demo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(demo)


def _client(stack, calls):
    def handler(request):
        calls.append((request.method, request.url.path, request.headers.get('authorization')))
        if request.url.path.endswith('/stack'):
            return httpx.Response(200, json=stack)
        if request.url.path.endswith('/register'):
            prefix = 'qif_quality_characteristics' if b'qif_quality_characteristics' in request.content else 'ceim_decision_1_1'
            return httpx.Response(200, json={'ontology_id': prefix + '_new'})
        if request.url.path.endswith('/transition'):
            assert json.loads(request.content)['target'] == 'in_review'
            return httpx.Response(200, json={'lifecycle_status': 'in_review'})
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_registers_each_missing_ontology_and_requests_review():
    calls = []
    results = demo.run('http://eif', 'read', 'write', _client({'layers': [{'ontologies': []}]}, calls))
    assert [(r['family'], r['status'], r['lifecycle']) for r in results] == [('Decision ontology', 'registered', 'in_review'), ('QIF', 'registered', 'in_review')]
    assert [c[1] for c in calls].count('/api/v1/ontologies/register') == 2
    assert calls[0][2] == 'Bearer read' and calls[1][2] == 'Bearer write'


def test_leaves_ontologies_already_on_the_stack_alone():
    calls = []
    stack = {'layers': [{'ontologies': [{'family': 'Decision ontology', 'ontology_id': 'd', 'status': 'approved'},
                                        {'family': 'QIF', 'ontology_id': 'q', 'status': 'in_review'}]}]}
    results = demo.run('http://eif', 'read', 'write', _client(stack, calls))
    assert [r['status'] for r in results] == ['present', 'present'] and len(calls) == 1


def test_shipped_files_parse_as_one_ontology():
    for entry in demo.SHIPPED:
        graph = rdflib.Graph().parse(data=demo.artifact(entry).decode('utf-8'), format='turtle')
        assert len(graph) > 10, entry['family']
