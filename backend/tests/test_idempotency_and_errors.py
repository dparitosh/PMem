"""Shared error contract and Idempotency-Key behaviour of the service runtime."""
import threading
import unittest

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel

from backend.eif_platform.api_errors import install_error_handlers
from backend.eif_platform.idempotency import IdempotencyMiddleware
from backend.eif_platform.openapi_contract import describe_agent_contract


class MemoryStore:
    def __init__(self):
        self.rows, self.lock = {}, threading.Lock()

    def claim(self, key, fingerprint, now):
        with self.lock:
            if key in self.rows:
                return False, self.rows[key]
            self.rows[key] = {'state': 'in_progress', 'fingerprint': fingerprint}
            return True, None

    def complete(self, key, record):
        self.rows[key] = record

    def release(self, key):
        if self.rows.get(key, {}).get('state') == 'in_progress':
            self.rows.pop(key)


class Item(BaseModel):
    name: str
    count: int


def make_app(store):
    app = FastAPI()
    calls = {'n': 0, 'fail': False}

    @app.post('/api/v1/items', status_code=201)
    def create(item: Item):
        calls['n'] += 1
        if calls['fail']:
            raise HTTPException(503, 'dependency down')
        return {'id': calls['n'], 'name': item.name}

    @app.get('/api/v1/items/{item_id}')
    def read(item_id: int):
        raise HTTPException(404, 'Item not found')

    @app.get('/api/v1/secure')
    def secure():
        raise HTTPException(401, 'Required API key is missing')

    install_error_handlers(app)
    app.add_middleware(IdempotencyMiddleware, store=store)
    return app, calls


class IdempotencyTests(unittest.TestCase):
    def setUp(self):
        self.store = MemoryStore()
        self.app, self.calls = make_app(self.store)
        self.client = TestClient(self.app)

    def post(self, body, key=None, auth='Bearer a'):
        headers = {'Authorization': auth}
        if key:
            headers['Idempotency-Key'] = key
        return self.client.post('/api/v1/items', json=body, headers=headers)

    def test_retry_with_same_key_replays_without_second_execution(self):
        first = self.post({'name': 'x', 'count': 1}, 'agent-run-1:step-3')
        second = self.post({'name': 'x', 'count': 1}, 'agent-run-1:step-3')
        self.assertEqual((first.status_code, second.status_code), (201, 201))
        self.assertEqual(first.json(), second.json())
        self.assertEqual(second.headers.get('idempotent-replayed'), 'true')
        self.assertEqual(self.calls['n'], 1)

    def test_no_key_keeps_previous_behaviour(self):
        self.post({'name': 'x', 'count': 1}); self.post({'name': 'x', 'count': 1})
        self.assertEqual(self.calls['n'], 2)

    def test_key_reused_with_different_body_is_rejected(self):
        self.post({'name': 'x', 'count': 1}, 'agent-run-1:step-3')
        response = self.post({'name': 'y', 'count': 1}, 'agent-run-1:step-3')
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()['code'], 'IDEMPOTENCY_KEY_REUSED')
        self.assertEqual(self.calls['n'], 1)

    def test_keys_are_scoped_to_the_caller(self):
        self.post({'name': 'x', 'count': 1}, 'shared-key-123', auth='Bearer a')
        self.post({'name': 'x', 'count': 1}, 'shared-key-123', auth='Bearer b')
        self.assertEqual(self.calls['n'], 2)

    def test_server_errors_are_not_stored_so_retry_executes(self):
        self.calls['fail'] = True
        self.assertEqual(self.post({'name': 'x', 'count': 1}, 'retry-after-5xx').status_code, 503)
        self.calls['fail'] = False
        self.assertEqual(self.post({'name': 'x', 'count': 1}, 'retry-after-5xx').status_code, 201)
        self.assertEqual(self.calls['n'], 2)

    def test_in_progress_and_invalid_keys(self):
        response = self.post({'name': 'x', 'count': 1}, 'bad key!')
        self.assertEqual((response.status_code, response.json()['code']), (400, 'IDEMPOTENCY_KEY_INVALID'))
        self.post({'name': 'x', 'count': 1}, 'running-key-1')
        key = next(iter(self.store.rows))
        self.store.rows[key] = {'state': 'in_progress', 'fingerprint': self.store.rows[key]['fingerprint']}
        response = self.post({'name': 'x', 'count': 1}, 'running-key-1')
        self.assertEqual((response.status_code, response.json()['code']), (409, 'IDEMPOTENCY_IN_PROGRESS'))
        self.assertTrue(response.json()['retryable'])
        self.assertEqual(response.headers['retry-after'], '2')

    def test_store_outage_fails_closed(self):
        class Down(MemoryStore):
            def claim(self, *a):
                raise RuntimeError('db down')
        app, calls = make_app(Down())
        response = TestClient(app).post('/api/v1/items', json={'name': 'x', 'count': 1}, headers={'Idempotency-Key': 'outage-key-1'})
        self.assertEqual((response.status_code, response.json()['code']), (503, 'IDEMPOTENCY_STORE_UNAVAILABLE'))
        self.assertEqual(calls['n'], 0)


class ErrorContractTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(make_app(MemoryStore())[0])

    def test_validation_error_lists_fields_without_echoing_input(self):
        response = self.client.post('/api/v1/items', json={'name': 'x', 'count': 'secret-value'})
        body = response.json()
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.headers['content-type'], 'application/problem+json')
        self.assertEqual(body['code'], 'VALIDATION_ERROR')
        self.assertFalse(body['retryable'])
        self.assertEqual(body['errors'][0]['field'], 'count')
        self.assertNotIn('secret-value', response.text)

    def test_http_errors_keep_detail_and_add_code(self):
        body = self.client.get('/api/v1/items/7').json()
        self.assertEqual((body['status'], body['code'], body['detail']), (404, 'NOT_FOUND', 'Item not found'))
        response = self.client.get('/api/v1/secure')
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.headers['www-authenticate'], 'Bearer')
        self.assertEqual(response.json()['code'], 'AUTHENTICATION_REQUIRED')

    def test_openapi_documents_errors_and_idempotency(self):
        app = make_app(MemoryStore())[0]
        document = describe_agent_contract(app.openapi())
        post = document['paths']['/api/v1/items']['post']
        self.assertIn('Idempotency-Key', [p['name'] for p in post['parameters']])
        self.assertIn('429', post['responses'])
        self.assertIn('Problem', document['components']['schemas'])
        get = document['paths']['/api/v1/items/{item_id}']['get']
        self.assertNotIn('Idempotency-Key', [p.get('name') for p in get.get('parameters', [])])


if __name__ == '__main__':
    unittest.main()
