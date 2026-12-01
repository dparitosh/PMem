"""Trace propagation, human confirmation gate, per-caller limits and the peer breaker."""
import unittest

import httpx
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient

from backend.eif_platform import confirmations, rate_limits, trace_context
from backend.eif_platform.api_errors import install_error_handlers


class MemoryStore:
    def __init__(self): self.rows = {}
    def save(self, key, value): self.rows[key] = value
    def take(self, key): return self.rows.pop(key, None)


def traced_app(**extra):
    from backend.eif_platform.service_runtime import RequestIdMiddleware
    app = FastAPI()
    install_error_handlers(app)
    for middleware in extra.get('middlewares', []):
        app.add_middleware(*middleware)
    app.add_middleware(RequestIdMiddleware)
    return app


class TraceTests(unittest.TestCase):
    def test_inbound_ids_flow_to_outbound_headers(self):
        app = traced_app()

        @app.get('/api/v1/echo')
        def echo():
            from backend.eif_platform.network import operation_headers
            return operation_headers()

        out = TestClient(app).get('/api/v1/echo', headers={
            'X-Request-ID': 'req-123', 'X-EIF-Initiator': 'agent', 'X-EIF-Agent-Run': 'run-9',
            'traceparent': '00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01'}).json()
        self.assertEqual(out['X-Request-ID'], 'req-123')
        self.assertEqual((out['X-EIF-Initiator'], out['X-EIF-Agent-Run']), ('agent', 'run-9'))
        self.assertTrue(out['traceparent'].startswith('00-0af765'))

    def test_browser_session_is_human_and_invalid_values_are_dropped(self):
        ctx = trace_context.from_headers({'authorization': 'Bearer eif_session_x', 'x-eif-initiator': 'root',
                                          'traceparent': 'junk', 'x-eif-agent-run': 'bad id!'}, 'r1')
        self.assertEqual((ctx.initiator, ctx.agent_run, ctx.traceparent), ('human', None, None))

    def test_agent_scope_marks_downstream_calls(self):
        with trace_context.agent_scope('run-42'):
            headers = trace_context.outbound_headers()
        self.assertEqual((headers['X-EIF-Initiator'], headers['X-EIF-Agent-Run']), ('agent', 'run-42'))
        self.assertNotIn('X-EIF-Initiator', trace_context.outbound_headers())


class ConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.store = MemoryStore()
        self.calls = 0
        app = traced_app()

        @app.post('/api/v1/admin/confirmations')
        def issue(body: dict, request: Request):
            return confirmations.issue(body['operation'], body.get('parameters', {}), request, store=self.store)

        params = lambda body, query: None if body.get('dry_run') else {'label': body.get('label')}

        @app.post('/api/v1/admin/delete-data', dependencies=[Depends(confirmations.require_confirmation('delete-data', params, store=self.store))])
        def delete(body: dict):
            self.calls += 1
            return {'deleted': body.get('label')}

        self.client = TestClient(app)

    def token(self, parameters, headers=None):
        return self.client.post('/api/v1/admin/confirmations', json={'operation': 'delete-data', 'parameters': parameters},
                                headers=headers or {})

    def test_without_confirmation_returns_428_and_runs_nothing(self):
        response = self.client.post('/api/v1/admin/delete-data', json={'label': 'Part'})
        self.assertEqual((response.status_code, response.json()['code']), (428, 'PRECONDITION_REQUIRED'))
        self.assertEqual(self.calls, 0)

    def test_token_is_single_use_and_bound_to_parameters(self):
        token = self.token({'label': 'Part'}).json()['confirmation_token']
        wrong = self.client.post('/api/v1/admin/delete-data', json={'label': 'Assembly'}, headers={'X-EIF-Confirmation': token})
        self.assertEqual(wrong.status_code, 403)
        token = self.token({'label': 'Part'}).json()['confirmation_token']
        ok = self.client.post('/api/v1/admin/delete-data', json={'label': 'Part'}, headers={'X-EIF-Confirmation': token})
        again = self.client.post('/api/v1/admin/delete-data', json={'label': 'Part'}, headers={'X-EIF-Confirmation': token})
        self.assertEqual((ok.status_code, again.status_code, self.calls), (200, 403, 1))

    def test_agents_cannot_request_or_redeem(self):
        agent = {'X-EIF-Initiator': 'agent'}
        self.assertEqual(self.token({'label': 'Part'}, agent).status_code, 403)
        token = self.token({'label': 'Part'}).json()['confirmation_token']
        response = self.client.post('/api/v1/admin/delete-data', json={'label': 'Part'}, headers={**agent, 'X-EIF-Confirmation': token})
        self.assertEqual((response.status_code, self.calls), (403, 0))

    def test_dry_run_needs_no_confirmation(self):
        self.assertEqual(self.client.post('/api/v1/admin/delete-data', json={'label': 'Part', 'dry_run': True}).status_code, 200)


class RateLimitTests(unittest.TestCase):
    def test_agent_run_limited_with_retry_after(self):
        import os
        os.environ['EIF_AGENT_RATE_LIMIT_PER_MINUTE'] = '3'
        try:
            app = traced_app(middlewares=[(rate_limits.RateLimitMiddleware,)])

            @app.get('/api/v1/items')
            def items():
                return []

            client = TestClient(app)
            run = {'X-EIF-Agent-Run': 'loop-1'}
            codes = [client.get('/api/v1/items', headers=run).status_code for _ in range(4)]
            self.assertEqual(codes, [200, 200, 200, 429])
            limited = client.get('/api/v1/items', headers=run)
            self.assertEqual(limited.json()['code'], 'RATE_LIMITED')
            self.assertTrue(limited.json()['retryable'])
            self.assertGreaterEqual(int(limited.headers['retry-after']), 1)
            self.assertEqual(client.get('/api/v1/items', headers={'X-EIF-Agent-Run': 'other'}).status_code, 200)
            self.assertEqual(client.get('/healthz').status_code, 404)  # exempt path reaches the app
        finally:
            os.environ.pop('EIF_AGENT_RATE_LIMIT_PER_MINUTE')


class BreakerTests(unittest.TestCase):
    def test_opens_after_failures_then_allows_one_probe(self):
        breaker, url = rate_limits.PeerBreaker(), 'http://127.0.0.1:9/api'
        for _ in range(5):
            breaker.before(url); breaker.record(url, False)
        with self.assertRaises(rate_limits.CircuitOpen):
            breaker.before(url)
        self.assertTrue(issubclass(rate_limits.CircuitOpen, httpx.TransportError))
        breaker.state[breaker.peer(url)]['open_until'] = 0
        breaker.before(url)  # probe allowed
        with self.assertRaises(rate_limits.CircuitOpen):
            breaker.before(url)  # second concurrent probe refused
        breaker.record(url, True)
        breaker.before(url)


if __name__ == '__main__':
    unittest.main()
