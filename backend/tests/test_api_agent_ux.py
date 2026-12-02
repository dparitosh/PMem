"""Noun route aliases, opt-in response shaping and generated agent descriptions."""
import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.eif_platform.openapi_contract import describe_agent_contract
from backend.eif_platform.response_shaping import ResponseShapingMiddleware
from backend.eif_platform.route_aliases import RouteAliasMiddleware, describe_aliases


def build():
    app = FastAPI()
    calls = []

    @app.post('/api/v1/ontologies/{oid}/publish')
    def publish(oid: str):
        calls.append(oid)
        return {'published': oid}

    @app.post('/api/v1/things/approve')
    def approve_old():
        return {'route': 'verb'}

    @app.post('/api/v1/things/approvals')
    def approvals_real():
        return {'route': 'noun'}

    from fastapi import APIRouter
    router = APIRouter(prefix='/api/v1/merges')

    @router.post('/{pid}/apply')
    def apply(pid: str):
        return {'applied': pid}

    app.include_router(router)

    @app.get('/api/v1/items')
    def items():
        return {'count': 5, 'items': [{'id': i, 'title': f't{i}', 'blob': 'x' * 50} for i in range(5)]}

    @app.get('/api/v1/raw')
    def raw():
        return [{'id': i} for i in range(3)]

    app.add_middleware(ResponseShapingMiddleware)
    app.add_middleware(RouteAliasMiddleware, routes_provider=lambda: app.routes)
    return app, calls


class AliasTests(unittest.TestCase):
    def test_noun_alias_reaches_same_handler(self):
        app, calls = build()
        client = TestClient(app)
        self.assertEqual(client.post('/api/v1/ontologies/o1/publications').json(), {'published': 'o1'})
        self.assertEqual(client.post('/api/v1/ontologies/o2/publish').json(), {'published': 'o2'})
        self.assertEqual(calls, ['o1', 'o2'])

    def test_alias_works_for_included_router(self):
        app, _ = build()
        self.assertEqual(TestClient(app).post('/api/v1/merges/p1/applications').json(), {'applied': 'p1'})
        self.assertIn('/api/v1/merges/{pid}/applications', describe_aliases(app.openapi(), app.routes)['paths'])

    def test_existing_noun_route_is_not_shadowed(self):
        client = TestClient(build()[0])
        self.assertEqual(client.post('/api/v1/things/approvals').json(), {'route': 'noun'})

    def test_openapi_lists_alias_and_deprecates_verb(self):
        app, _ = build()
        doc = describe_agent_contract(describe_aliases(app.openapi(), app.routes))
        self.assertIn('/api/v1/ontologies/{oid}/publications', doc['paths'])
        old = doc['paths']['/api/v1/ontologies/{oid}/publish']['post']
        self.assertTrue(old['deprecated'])
        self.assertEqual(old['x-eif-preferred-path'], '/api/v1/ontologies/{oid}/publications')
        self.assertEqual(old['x-eif-risk'], 'high')
        self.assertIn('Idempotency-Key', old['description'])
        listing = doc['paths']['/api/v1/items']['get']
        self.assertEqual(listing['x-eif-risk'], 'read')
        self.assertIn('eif_limit', [p['name'] for p in listing['parameters']])


class ShapingTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(build()[0])

    def test_unchanged_without_parameters(self):
        self.assertEqual(len(self.client.get('/api/v1/items').json()['items']), 5)

    def test_limit_cursor_and_fields(self):
        first = self.client.get('/api/v1/items', params={'eif_limit': 2, 'eif_fields': 'id,title'})
        body = first.json()
        self.assertEqual(body['items'], [{'id': 0, 'title': 't0'}, {'id': 1, 'title': 't1'}])
        self.assertEqual((body['_page']['total'], first.headers['x-eif-total-count']), (5, '5'))
        second = self.client.get('/api/v1/items', params={'eif_limit': 2, 'eif_cursor': first.headers['x-eif-next-cursor']})
        self.assertEqual([i['id'] for i in second.json()['items']], [2, 3])

    def test_array_response_and_invalid_limit(self):
        self.assertEqual(self.client.get('/api/v1/raw', params={'eif_limit': 1}).json(), [{'id': 0}])
        bad = self.client.get('/api/v1/raw', params={'eif_limit': 0})
        self.assertEqual(bad.status_code, 422)


if __name__ == '__main__':
    unittest.main()
