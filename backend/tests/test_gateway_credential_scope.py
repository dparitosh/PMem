"""Dependency-free gateway credential regression tests."""
import os
import unittest
from unittest.mock import patch
from backend.eif_platform.network import gateway_subscription_headers


class GatewayScopeTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, {
            'EIF_API_GATEWAY_URL': 'https://Gateway.example/eif',
            'EIF_APIM_SUBSCRIPTION_KEY': 'fixture-only',
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def test_equivalent_origin(self):
        self.assertEqual(gateway_subscription_headers('https://gateway.example:443/eif/graph'),
                         {'Ocp-Apim-Subscription-Key': 'fixture-only'})

    def test_foreign_and_traversal_targets(self):
        for target in (
            'http://gateway.example/eif/graph',
            'https://evil.example/eif/graph',
            'https://gateway.example/eifx/graph',
            'https://gateway.example/eif/../other',
            'https://gateway.example/eif/%2e%2e/other',
            'https://gateway.example/eif/a%2f..%2f../other',
            'https://user:secret@gateway.example/eif/graph',
            'https://gateway.example:bad/eif/graph',
        ):
            with self.subTest(target=target):
                self.assertEqual(gateway_subscription_headers(target), {})

    def test_no_subscription(self):
        os.environ['EIF_APIM_SUBSCRIPTION_KEY'] = ''
        self.assertEqual(gateway_subscription_headers('https://gateway.example/eif/graph'), {})
