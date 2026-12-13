"""Pytest collection policy for backend tests.

Some historical files in this folder are manual live-environment scripts. They
perform HTTP calls, wait for services, or mutate Neo4j at module import time.
Keeping them out of default collection makes `pytest backend/tests` reliable
while preserving the scripts for explicit acceptance runs.

The maintained Neo4j connectivity/schema diagnostic is
deploy/infra/windows/test-eif-neo4j.ps1; superseded one-off diagnostics were removed.
"""

from __future__ import annotations

import os
import sys

import pytest


_MANUAL_LIVE_TESTS = [
    "test_api_smoke.py",
]


collect_ignore = (
    []
    if os.getenv("RUN_MANUAL_INTEGRATION_TESTS") == "1"
    else _MANUAL_LIVE_TESTS
)


@pytest.fixture(autouse=True)
def _isolate_agent_telemetry(monkeypatch):
    """Keep unit tests independent of the customer PostgreSQL instance."""
    try:
        from backend.agentic_service.telemetry import telemetry
        from backend.mesh_store import InMemoryRegistry
        from backend.agentic_service import sessions
    except ImportError:
        yield
        return
    monkeypatch.setattr(telemetry, "store", InMemoryRegistry("agent-telemetry-test"))
    monkeypatch.setattr(sessions, 'store', InMemoryRegistry('agent-session-test'))
    monkeypatch.setattr(sessions, 'prune', lambda: None)
    yield


def pytest_sessionfinish(session, exitstatus):
    """Always release test-created Spark JVMs before the CI Python process exits.

    Spark is optional in EIF, but a locally initialized JVM can otherwise keep
    pytest alive after its final assertion. This is test infrastructure only;
    production shutdown remains owned by the data-pipeline service lifespan.
    """
    try:
        module = sys.modules.get("backend.data_pipeline_service.runner")
        runner = getattr(module, "runner", None)
        if runner is not None:
            runner.shutdown()
    except Exception:
        # A Spark import/runtime may be intentionally absent from a unit-test
        # environment. Never turn test cleanup into a false failure.
        pass


@pytest.fixture(autouse=True)
def _isolate_object_identity(monkeypatch):
    """Unit tests must never allocate identifiers in a customer database."""
    from contextlib import contextmanager
    from threading import RLock
    from backend.mesh_store import InMemoryRegistry
    from backend.eif_platform import resource_identity
    class IdentityStore(InMemoryRegistry):
        def __init__(self):super().__init__();self.lock=RLock()
        @contextmanager
        def advisory_lock(self,key):
            with self.lock:yield True
    monkeypatch.setattr(resource_identity,'registry',IdentityStore())
    monkeypatch.setattr(resource_identity,'configuration',IdentityStore())


@pytest.fixture(autouse=True)
def _isolate_approval_matrix(monkeypatch, _isolate_object_identity):
    from backend.eif_platform import approval_matrix, resource_identity
    monkeypatch.setattr(approval_matrix,'configuration',resource_identity.configuration)


@pytest.fixture(autouse=True)
def _offline_investigations(monkeypatch):
    """Unit tests read the Engineering ODS example files; the product reads investigations from the published graph."""
    from pathlib import Path
    folder = Path(__file__).resolve().parents[2] / 'deploy' / 'standalone' / 'engineering_ods'
    monkeypatch.setenv('CI_INVESTIGATION_SCENARIO', str(folder / 'scenario.json'))
    monkeypatch.setenv('CI_INVESTIGATION_SCENARIO_DIR', str(folder / 'scenarios'))
