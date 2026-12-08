"""The corrective hand-off is readable by the decision owner or Change Control only."""
import asyncio

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from backend.agentic_service import goal_routes
from backend.eif_platform import authorization

CC_KEY = 'change-control-read-key-0123456789abcdef'
GRAPH_KEY = 'graph-read-key-0123456789abcdefghij'
RUN_ID = 'goal-' + 'a' * 32


def _request(key=None):
    headers = [(b'authorization', f'Bearer {key}'.encode())] if key else []
    return Request({'type': 'http', 'method': 'GET', 'path': '/api/v1/x', 'headers': headers,
                    'query_string': b'', 'client': ('127.0.0.1', 1)})


@pytest.fixture
def environment(monkeypatch):
    monkeypatch.delenv('EIF_CREDENTIAL_STORE', raising=False)
    monkeypatch.delenv('AUTH_MODE', raising=False)
    monkeypatch.delenv('EIF_REQUIRE_TOKEN_ACTOR', raising=False)
    monkeypatch.delenv('CHANGE_CONTROL_READ_TOKEN_ACTOR', raising=False)
    monkeypatch.setenv('GRAPH_READ_TOKEN', GRAPH_KEY)
    monkeypatch.setenv('CHANGE_CONTROL_READ_TOKEN', CC_KEY)
    return monkeypatch


def test_change_control_profile_identifies_only_its_own_key(environment):
    assert authorization.change_control_identity(_request(CC_KEY)) == 'change-control'
    assert authorization.change_control_identity(_request(GRAPH_KEY)) is None
    assert authorization.change_control_identity(_request()) is None


def test_change_control_key_does_not_grant_graph_reads(environment):
    with pytest.raises(HTTPException) as refused:
        authorization.graph_read_identity(_request(CC_KEY))
    assert refused.value.status_code == 403


def test_other_graph_readers_are_refused_the_handoff(environment):
    environment.setattr(goal_routes, 'store', _Store({RUN_ID: _decided_record()}))
    with pytest.raises(HTTPException) as refused:
        asyncio.run(goal_routes.correction_handoff_evidence(RUN_ID, _request(GRAPH_KEY)))
    # The graph key is valid, but the caller is not the owner of this decision.
    assert refused.value.status_code == 403


def test_change_control_passes_the_owner_gate(environment):
    # Without a recorded selection the handler stops with 404 after the access
    # check, which shows the Change Control caller was not refused earlier.
    environment.setattr(goal_routes, 'store', _Store({RUN_ID: {'owner': 'someone-else'}}))
    with pytest.raises(HTTPException) as reached:
        asyncio.run(goal_routes.correction_handoff_evidence(RUN_ID, _request(CC_KEY)))
    assert reached.value.status_code == 404


def test_unknown_run_is_not_found_for_change_control(environment):
    environment.setattr(goal_routes, 'store', _Store({}))
    with pytest.raises(HTTPException) as missing:
        asyncio.run(goal_routes.correction_handoff_evidence(RUN_ID, _request(CC_KEY)))
    assert missing.value.status_code == 404


def test_missing_credentials_are_refused_before_the_record_is_read(environment):
    environment.setattr(goal_routes, 'store', _Store({RUN_ID: _decided_record()}))
    with pytest.raises(HTTPException) as refused:
        asyncio.run(goal_routes.correction_handoff_evidence(RUN_ID, _request()))
    assert refused.value.status_code in {401, 403}


class _Store:
    def __init__(self, records):
        self.records = records

    def get(self, run_id):
        return self.records.get(run_id)


def _decided_record():
    return {'owner': 'engineer-a', 'correction_selection': {'option_iri': 'urn:option:1'},
            'rca_signoff': {'case_digest': 'c' * 64}}
