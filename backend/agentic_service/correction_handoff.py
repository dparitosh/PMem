"""Freeze the advisory handoff from D5 to the owning Change Control service."""

from .recovery import fingerprint


def build_correction_handoff(decision, evidence, selection):
    """Identify the decision and affected scope without granting execution authority."""
    case = evidence["decision_case"]
    affected = case.get("affected_item") or {}
    handoff = {
        "stage": "D6",
        "status": "awaiting_correction_authorization",
        "decision_run_id": decision.get("run_id"),
        "case_digest": decision.get("submission_fingerprint"),
        "selection_digest": fingerprint(selection),
        "evidence_digest": selection.get("evidence_digest"),
        "selected_option_iri": selection.get("option_iri"),
        "source_provider_id": case.get("source_provider_id"),
        "source_change_id": case.get("source_change_id"),
        "governed_request_id": case.get("governed_request_id"),
        "governed_plan_digest": case.get("governed_plan_digest"),
        "affected_revision_iri": affected.get("revision_uri"),
        "configuration_iri": affected.get("configuration"),
    }
    if any(not isinstance(value, str) or not value.strip() for value in handoff.values()):
        return None

    if case.get("source_issue_id"):
        handoff["source_issue_id"] = case["source_issue_id"]
    if case.get("change_request_number"):
        handoff["change_request_number"] = case["change_request_number"]
    if case.get("change_order_scope") == "event_processing" and case.get("change_order_number"):
        handoff["event_processing_order_number"] = case["change_order_number"]
    return {**handoff, "handoff_digest": fingerprint(handoff)}


def retained_correction_handoff(decision, evidence):
    """Reproduce only an intact handoff for the retained correction selection."""
    handoff = decision.get("correction_handoff")
    selection = decision.get("correction_selection")
    if not handoff or not selection:
        return None
    expected = build_correction_handoff(decision, evidence, selection)
    return handoff if handoff == expected else None
