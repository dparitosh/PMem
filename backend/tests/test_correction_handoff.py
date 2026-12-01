from copy import deepcopy

from backend.agentic_service.correction_handoff import (
    build_correction_handoff,
    retained_correction_handoff,
)


def test_handoff_preserves_scope_and_distinguishes_event_processing_order():
    evidence = {
        "decision_case": {
            "source_provider_id": "QMS",
            "source_change_id": "urn:qms:change:1",
            "source_issue_id": "urn:qms:issue:2",
            "governed_request_id": "request-1",
            "governed_plan_digest": "a" * 64,
            "affected_item": {"revision_uri": "urn:part:rev-1", "configuration": "urn:config:1"},
            "change_request_number": "CR-1",
            "change_order_number": "CO-1",
            "change_order_scope": "event_processing",
        },
    }
    selection = {
        "option_iri": "urn:option:1",
        "evidence_digest": "b" * 64,
        "selected_by": "engineering-reviewer",
        "selected_at": "2026-11-28T10:00:00Z",
        "rationale": "Addresses both verified findings",
    }
    decision = {
        "run_id": "goal-1",
        "submission_fingerprint": "c" * 64,
        "correction_selection": selection,
    }
    handoff = build_correction_handoff(decision, evidence, selection)
    decision["correction_handoff"] = handoff

    assert handoff["stage"] == "D6"
    assert handoff["status"] == "awaiting_correction_authorization"
    assert handoff["event_processing_order_number"] == "CO-1"
    assert handoff["case_digest"] == decision["submission_fingerprint"]
    assert handoff["selected_option_iri"] == selection["option_iri"]
    assert retained_correction_handoff(decision, evidence) == handoff

    amended = deepcopy(evidence)
    amended["decision_case"]["affected_item"]["configuration"] = "urn:config:2"
    assert retained_correction_handoff(decision, amended) is None

    altered = deepcopy(decision)
    altered["correction_selection"]["rationale"] = "Different decision"
    assert retained_correction_handoff(altered, evidence) is None
    altered = deepcopy(decision)
    altered["correction_handoff"]["status"] = "authorized"
    assert retained_correction_handoff(altered, evidence) is None

    incomplete = deepcopy(evidence)
    del incomplete["decision_case"]["source_change_id"]
    assert build_correction_handoff(decision, incomplete, selection) is None
