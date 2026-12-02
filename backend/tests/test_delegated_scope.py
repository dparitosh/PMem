"""Agent runs act within the submitting person's credential scope."""
import hashlib
import os
import time
import unittest
from unittest import mock

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from backend.eif_platform import trace_context as tc


def inbound(token):
    return tc.TraceContext(request_id='r', auth={'inbound': hashlib.sha256(token.encode()).hexdigest()})


class DelegationTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {'EIF_DELEGATION_SIGNING_KEY': 'unit-test-signing-secret'})
        patcher.start(); self.addCleanup(patcher.stop)

    def test_signed_assertion_round_trip_and_tamper_detection(self):
        signed = tc.sign_delegation({'actor': 'alice', 'profiles': ['GRAPH_READ_TOKEN'], 'run': 'run-1', 'exp': time.time() + 60})
        self.assertEqual(tc.verify_delegation(signed)['actor'], 'alice')
        body, _, sig = signed.partition('.')
        with self.assertRaises(tc.InvalidDelegation):
            tc.verify_delegation(body + '.' + '0' * len(sig))
        expired = tc.sign_delegation({'actor': 'a', 'profiles': [], 'exp': time.time() - 1})
        with self.assertRaises(tc.InvalidDelegation):
            tc.verify_delegation(expired)

    def test_submitter_principal_is_captured_from_inbound_credential_only(self):
        with tc.trace_scope(inbound('caller-token')):
            tc.record_credential('AGENTIC_APPROVAL_TOKEN', 'server-own-token', 'svc')  # server checking its own key
            self.assertIsNone(tc.submitting_principal())
            tc.record_credential('GRAPH_READ_TOKEN', 'caller-token', 'alice', ['GRAPH_READ_TOKEN', 'INGESTION_WRITE_TOKEN'])
            self.assertEqual(tc.submitting_principal(), {'actor': 'alice', 'profiles': ['GRAPH_READ_TOKEN', 'INGESTION_WRITE_TOKEN']})

    def test_agent_scope_sends_signed_assertion(self):
        with tc.agent_scope('run-7', {'actor': 'alice', 'profiles': ['GRAPH_READ_TOKEN']}, time.time() + 60):
            headers = tc.outbound_headers()
        claims = tc.verify_delegation(headers['X-EIF-On-Behalf-Of'])
        self.assertEqual((claims['actor'], claims['profiles'], claims['run']), ('alice', ['GRAPH_READ_TOKEN'], 'run-7'))
        self.assertEqual(headers['X-EIF-Initiator'], 'agent')

    def test_receiving_service_refuses_profiles_outside_delegation(self):
        claims = {'actor': 'alice', 'profiles': ['GRAPH_READ_TOKEN'], 'run': 'run-7', 'exp': time.time() + 60}
        context = tc.TraceContext(request_id='r', initiator='agent', on_behalf=claims,
                                  auth={'inbound': hashlib.sha256(b'service-token').hexdigest()})
        with tc.trace_scope(context):
            tc.record_credential('GRAPH_READ_TOKEN', 'service-token', 'svc')  # allowed
            with self.assertRaises(HTTPException) as refused:
                tc.record_credential('INGESTION_WRITE_TOKEN', 'service-token', 'svc')
        self.assertEqual(refused.exception.status_code, 403)
        self.assertIn('alice', refused.exception.detail)

    def test_middleware_rejects_forged_assertion_and_trusts_valid_one(self):
        from backend.eif_platform.api_errors import install_error_handlers
        from backend.eif_platform.service_runtime import RequestIdMiddleware
        app = FastAPI(); install_error_handlers(app); app.add_middleware(RequestIdMiddleware)

        @app.get('/api/v1/who')
        def who():
            context = tc.current()
            return {'initiator': context.initiator, 'actor': (context.on_behalf or {}).get('actor')}

        client = TestClient(app)
        forged = client.get('/api/v1/who', headers={'X-EIF-On-Behalf-Of': 'e30.deadbeef'})
        self.assertEqual((forged.status_code, forged.json()['code']), (401, 'DELEGATION_INVALID'))
        good = tc.sign_delegation({'actor': 'alice', 'profiles': ['GRAPH_READ_TOKEN'], 'run': 'run-9', 'exp': time.time() + 60})
        self.assertEqual(client.get('/api/v1/who', headers={'X-EIF-On-Behalf-Of': good}).json(), {'initiator': 'agent', 'actor': 'alice'})


if __name__ == '__main__':
    unittest.main()
