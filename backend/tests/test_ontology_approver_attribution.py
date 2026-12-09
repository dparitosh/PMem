from __future__ import annotations

import pytest

from backend.eif_platform.authorization import recorded_approver
from backend.ontology_service.catalog import OntologyCatalog


@pytest.fixture
def token_mode(monkeypatch):
    monkeypatch.delenv("AUTH_MODE", raising=False)


def test_token_mode_records_the_named_approver_not_the_credential_actor(token_mode):
    assert recorded_approver("deployment-bootstrap", {"approved_by": "dparitosh"}) == "dparitosh"


def test_token_mode_trims_the_declared_approver(token_mode):
    assert recorded_approver("deployment-bootstrap", {"approved_by": "  dparitosh  "}) == "dparitosh"


@pytest.mark.parametrize("payload", [{}, {"approved_by": ""}, {"approved_by": "   "}, {"approved_by": 42}, {"approved_by": "x" * 129}])
def test_token_mode_falls_back_to_the_credential_actor_without_a_usable_name(token_mode, payload):
    assert recorded_approver("deployment-bootstrap", payload) == "deployment-bootstrap"


def test_entra_mode_keeps_the_established_identity(monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "entra")
    assert recorded_approver("gateway-user@example.test", {"approved_by": "someone-else"}) == "gateway-user@example.test"


def test_disabled_mode_keeps_the_established_identity(monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "disabled")
    assert recorded_approver("local-development", {"approved_by": "someone-else"}) == "local-development"


def test_approval_event_records_the_human_and_the_authorizing_credential(tmp_path):
    catalog = OntologyCatalog(root=tmp_path / "catalog")
    record = catalog.register(
        content=b'@prefix ex: <https://example.test/> . ex:Part ex:label "Part" .',
        filename="part.ttl", ontology_name="Part", prefix="part",
    )
    ontology_id = record["ontology_id"]
    catalog.transition(ontology_id=ontology_id, target="in_review", actor="steward")

    approved = catalog.transition(
        ontology_id=ontology_id, target="approved", actor="dparitosh",
        reason="Reviewed", credential_actor="deployment-bootstrap",
    )

    event = approved["lifecycle_events"][-1]
    assert event["to"] == "approved"
    assert event["actor"] == "dparitosh"
    assert event["credential_actor"] == "deployment-bootstrap"


def test_event_has_no_credential_field_when_the_names_match(tmp_path):
    catalog = OntologyCatalog(root=tmp_path / "catalog")
    record = catalog.register(
        content=b'@prefix ex: <https://example.test/> . ex:Part ex:label "Part" .',
        filename="part.ttl", ontology_name="Part", prefix="part",
    )
    review = catalog.transition(ontology_id=record["ontology_id"], target="in_review", actor="steward",
                                credential_actor="steward")
    assert "credential_actor" not in review["lifecycle_events"][-1]
