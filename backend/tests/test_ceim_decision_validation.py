import pytest

from backend.ceim.decision_validation import validate_case


PROJECTION = """
@prefix d: <https://depo.example.org/ceim/decision/1.0/> .
@prefix x: <urn:case:> .
x:c a d:PermanentCorrectionCase ; d:changeRequest x:cr ;
    d:affectedRevision x:r ; d:configuration x:cfg ; d:criterion x:k ; d:option x:o .
x:k a d:Criterion .
x:o a d:Option ; d:addressesFinding x:cause, x:escape .
x:cause a d:OccurrenceCauseFinding ; d:verificationEvidence x:e1 .
x:escape a d:EscapePointFinding ; d:verificationEvidence x:e2 .
x:e1 a d:Evidence ; d:sourceRecord x:source1 ; d:applicableRevision x:r ; d:configuration x:cfg .
x:e2 a d:Evidence ; d:sourceRecord x:source2 ; d:applicableRevision x:r ; d:configuration x:cfg .
"""


def check(projection=PROJECTION, cr="urn:case:cr"):
    return validate_case(projection, "urn:case:c", cr)


def test_complete_projection_is_advisory_and_returns_revision_matched_option():
    result = check()
    assert result["conforms"]
    assert result["advisory_only"]
    assert result["revision_matched_correction_options"] == ["urn:case:o"]


@pytest.mark.parametrize("source,replacement", [
    ("source2 ; d:applicableRevision x:r ; d:configuration x:cfg",
     "source2 ; d:applicableRevision x:r ; d:configuration x:wrong"),
    ("source2 ; d:applicableRevision x:r", "source2 ; d:applicableRevision x:wrong"),
    ("d:affectedRevision x:r ;", "d:affectedRevision x:r, x:unverified ;"),
    ("x:cause a d:OccurrenceCauseFinding", "x:cause a d:OccurrenceCauseFinding, d:EscapePointFinding"),
    ("; d:verificationEvidence x:e2", ""),
])
def test_unsupported_correction_remains_on_hold(source, replacement):
    result = check(PROJECTION.replace(source, replacement))
    assert result["validation_status"] == "nonconformant"
    assert not result["conforms"]
    assert not result["revision_matched_correction_options"]


def test_mismatched_change_request_is_rejected():
    with pytest.raises(ValueError, match="selected case and Change Request"):
        check(cr="urn:case:other")

def test_projection_cannot_supply_its_own_schema_or_inferred_type():
    for assertion in (
        'x:fake <http://www.w3.org/2000/01/rdf-schema#subClassOf> d:Evidence .',
        'x:o a d:RootAndEscapeLinkedOption .',
    ):
        with pytest.raises(ValueError, match="declared links"):
            check(PROJECTION + assertion)

@pytest.mark.parametrize("both, status", [(True, "entailed"), (False, "not_entailed")])
def test_owl_dl_case_inference(both, status):
    from backend.ontology_service.decision_entailment import DecisionEntailmentRequest, check_option_links
    from backend.ontology_service.owl_dl import capabilities

    if not capabilities()["available"]:
        pytest.skip("The offline OWL-DL worker is unavailable")
    projection = PROJECTION if both else PROJECTION.replace("x:cause, x:escape", "x:cause")
    result = check_option_links(DecisionEntailmentRequest(
        turtle=projection, case_iri="urn:case:c", change_request_iri="urn:case:cr", option_iri="urn:case:o",
    ))
    assert result["status"] == status
    assert result["authority_verified"] is False


def test_inconsistent_baseline_never_establishes_entailment(monkeypatch):
    from backend.ontology_service import decision_entailment as module

    monkeypatch.setattr(module, "semantic_dependencies", lambda: {})
    monkeypatch.setattr(module, "inspect_graph", lambda *args, **kwargs: {
        "status": "inconsistent", "consistency_verified": True,
    })
    result = module.check_option_links(module.DecisionEntailmentRequest(
        turtle=PROJECTION, case_iri="urn:case:c", change_request_iri="urn:case:cr", option_iri="urn:case:o",
    ))
    assert result["status"] == "unknown"
    assert result["reason"] == "baseline_consistency_required"

@pytest.mark.asyncio
async def test_plm_assessment_rejects_service_results_for_other_projection(monkeypatch):
    from backend.agentic_service import goal_routes, router
    from backend.depo_platform import network

    monkeypatch.setattr(router, "_base", lambda service: "http://127.0.0.1")
    monkeypatch.setattr(network, "service_bearer_headers", lambda *args, **kwargs: {})

    class Response:
        def json(self):
            return {"case_iri": "urn:case:c", "change_request_iri": "urn:case:cr",
                    "projection_sha256": "wrong", "conforms": True}

    async def response(*args, **kwargs):
        return Response()

    monkeypatch.setattr(router, "_bounded_tool_request", response)
    evidence = {
        "decision_case": {"source_change_id": "urn:case:cr"},
        "decision_projection": {"case_iri": "urn:case:c", "option_iri": "urn:case:o", "turtle": PROJECTION},
    }
    result = await goal_routes._assess_plm_projection(evidence)
    assert result["status"] == "evidence_mismatch"
    assert result["authority_verified"] is False
    assert result["projection_sha256"] != "wrong"

@pytest.mark.asyncio
async def test_plm_projection_persists_and_replays_hold_without_model(monkeypatch):
    from backend.agentic_service import goal_routes as routes

    retained = {}
    monkeypatch.setattr(routes, "store", retained)
    monkeypatch.setattr(routes, "graph_read_identity", lambda request: "reviewer")
    monkeypatch.setattr(routes.sessions, "owner", lambda request, actor: actor)

    async def checks(evidence):
        pytest.fail("The start request must not run the reasoner")

    async def model_unavailable(*args, **kwargs):
        pytest.fail("A deterministic correction hold must not need an LLM")

    async def saved(run_id, request):
        return routes.public(retained[run_id])

    monkeypatch.setattr(routes, "_assess_plm_projection", checks)
    monkeypatch.setattr(routes, "_create_goal", model_unavailable)
    monkeypatch.setattr(routes, "enqueue", lambda record: retained.setdefault(record["run_id"], record))
    monkeypatch.setattr(routes, "goal_status", saved)
    evidence = {
        "reconciliation_id": "review-one", "run_id": "processing-one",
        "decision_case": {"source_change_id": "urn:case:cr", "governed_request_id": "local-cr-one"},
        "decision_projection": {"case_iri": "urn:case:c", "option_iri": "urn:case:o", "turtle": PROJECTION},
    }
    first = await routes._start_plm_goal(evidence, None)
    second = await routes._start_plm_goal(evidence, None)
    assert first == second
    assert first["status"] == "queued"
    assert first["decision_case"]["governed_request_id"] == "local-cr-one"
    assert "turtle" not in str(first)

@pytest.mark.parametrize("decision_type", ["permanent_correction", None])
def test_missing_projection_cannot_publish_a_correction_recommendation(decision_type):
    from backend.agentic_service import goal_routes as routes
    from uuid import NAMESPACE_URL, uuid5

    evidence = {
        "reconciliation_id": "review-one", "run_id": "processing-one",
        "decision_case": {"source_change_id": "urn:case:cr", "decision_type": decision_type},
    }
    stale_result = {"status": "completed", "result": {
        "disposition": "recommend_for_review", "summary": "Recommend correction.",
        "rationale": "Model opinion.", "next_action": "Implement it.",
    }, "plm_check": {"status": "projection_missing"}}
    result = routes.plm_publication_summary(stale_result, evidence)
    assert result["disposition"] == "needs_evidence"
    assert "No verification evidence" in result["rationale"]
    old_run = str(uuid5(NAMESPACE_URL, "eif:plm-decision:review-one:processing-one"))
    assert routes._plm_submission_id(evidence) != old_run

def test_advisory_plm_response_uses_controlled_review_language():
    from backend.agentic_service.goal_routes import plm_publication_summary

    evidence = {"decision_case": {"decision_type": "advisory"},
                "reconciliation_id": "review-one", "run_id": "process-one"}
    decision = {"status": "completed", "result": {
        "disposition": "recommend_for_review", "summary": "Select Option B.",
        "rationale": "Release Option B.", "next_action": "Implement it now.",
    }}
    result = plm_publication_summary(decision, evidence)
    assert result["disposition"] == "review_required"
    assert "Release Option B" not in str(result)
    assert result["next_action"].startswith("Open the decision run")


def test_reassessment_ids_distinguish_attempts_and_preserve_retries():
    from backend.agentic_service.goal_routes import _plm_submission_id
    from uuid import UUID

    evidence = {"decision_case": {"decision_type": "permanent_correction"},
                "reconciliation_id": "review-one", "run_id": "process-one"}
    initial = _plm_submission_id(evidence)
    first = UUID(int=1)
    second = UUID(int=2)
    assert len({initial, _plm_submission_id(evidence, first), _plm_submission_id(evidence, second)}) == 3
    assert _plm_submission_id(evidence, first) == _plm_submission_id(evidence, first)

@pytest.mark.asyncio
async def test_plm_worker_claims_once_and_persists_hold(monkeypatch):
    from contextlib import asynccontextmanager
    from datetime import datetime, timedelta, timezone
    from backend.agentic_service import goal_routes as routes

    evidence = {
        "reconciliation_id": "review-one", "run_id": "processing-one",
        "decision_case": {"source_change_id": "urn:case:cr", "decision_type": "advisory"},
        "decision_projection": {"case_iri": "urn:case:c", "option_iri": "urn:case:o", "turtle": PROJECTION},
    }
    queued = {
        "run_id": "goal-one", "status": "queued", "execution_mode": "deterministic",
        "deadline_at": (datetime.now(timezone.utc) + timedelta(seconds=30)).isoformat(),
        "decision_case": evidence["decision_case"],
        "context": {"plm_decision": True, "reconciliation_id": "review-one", "run_id": "processing-one"},
        "submission_fingerprint": routes._plm_check_fingerprint(evidence),
    }

    class Store:
        record = queued

        def compare_and_put(self, run_id, before, after):
            if self.record != before:
                return False
            self.record = after
            return True

    @asynccontextmanager
    async def heartbeat(*args):
        yield

    async def reload_evidence(reconciliation_id):
        assert reconciliation_id == "review-one"
        return evidence

    calls = []

    async def assess(source):
        calls.append(source)
        return {"status": "entailed", "authority_verified": False}

    store = Store()
    monkeypatch.setattr(routes, "store", store)
    monkeypatch.setattr(routes, "execution_heartbeat", heartbeat)
    monkeypatch.setattr(routes, "_plm_decision_evidence", reload_evidence)
    monkeypatch.setattr(routes, "_assess_plm_projection", assess)
    await routes.execute_candidate(queued)
    await routes.execute_candidate(queued)
    assert calls == [evidence]
    assert store.record["status"] == "completed"
    assert store.record["result"]["disposition"] == "needs_evidence"

@pytest.mark.asyncio
@pytest.mark.parametrize("retained_revision,status", [
    ("urn:case:other", "source_scope_mismatch"),
    (None, "source_scope_unverified"),
])
async def test_plm_holds_projection_outside_retained_source_scope(monkeypatch, retained_revision, status):
    from backend.agentic_service import goal_routes, router
    from backend.depo_platform import network
    from backend.ceim.decision_validation import validate_case

    monkeypatch.setattr(router, "_base", lambda service: "http://127.0.0.1")
    monkeypatch.setattr(network, "service_bearer_headers", lambda *args, **kwargs: {})

    class Response:
        def json(self):
            return validate_case(PROJECTION, "urn:case:c", "urn:case:cr")

    async def response(client, method, endpoint, **kwargs):
        assert endpoint.endswith("/ceim/decisions/validate")
        return Response()

    monkeypatch.setattr(router, "_bounded_tool_request", response)
    evidence = {
        "decision_case": {"source_change_id": "urn:case:cr",
                          "affected_item": {"revision_uri": retained_revision, "configuration": "urn:case:cfg"}},
        "decision_projection": {"case_iri": "urn:case:c", "option_iri": "urn:case:o", "turtle": PROJECTION},
    }
    assert (await goal_routes._assess_plm_projection(evidence))["status"] == status

@pytest.mark.parametrize("changed_field", [None, "event_plan_digest", "artifact_ids", "configuration_id"])
def test_plm_evidence_requires_exact_governed_processing_scope(monkeypatch, changed_field):
    from fastapi import HTTPException
    from backend.data_pipeline_service import event_change, speed_router

    monkeypatch.setattr(event_change, "valid", lambda record: True)
    event = "plm-one"
    artifact = "sha256:one"
    plan = {"reconciliation_id": "review-one", "event_ids": [event], "artifact_ids": [artifact],
            "event_intent_digest": "intent-one", "configuration_id": None,
            "job_id": "job-one", "job_version": 1}
    change = {"change_request": {"state": "executed", "request_id": "cr-one", "plan": plan,
                                "plan_digest": "plan-one"}, "receipt": {"run_id": "run-one"}}
    manifest = {"event_change_id": "cr-one", "event_review_id": "review-one",
                "event_plan_digest": "plan-one", "event_intent_digest": "intent-one", "artifact_ids": [artifact]}
    run = {"run_id": "run-one", "job_id": "job-one", "job_version": 1, "input_manifest": manifest}
    if changed_field is None:
        speed_router._verify_decision_processing_scope(change, run, "review-one", [event], artifact)
    else:
        manifest[changed_field] = ["sha256:other"] if changed_field == "artifact_ids" else "different"
        with pytest.raises(HTTPException) as error:
            speed_router._verify_decision_processing_scope(change, run, "review-one", [event], artifact)
        assert error.value.status_code == 409

def test_d4_receipt_lists_source_records_for_both_findings():
    result = check()
    evidence = result["option_source_evidence"]["urn:case:o"]
    assert {(row["finding_iri"], row["source_record_iri"]) for row in evidence} == {
        ("urn:case:cause", "urn:case:source1"),
        ("urn:case:escape", "urn:case:source2"),
    }
    assert all(row["affected_revision_iris"] == ["urn:case:r"] for row in evidence)


def test_ambiguous_source_link_does_not_satisfy_d4():
    result = check(PROJECTION.replace("d:sourceRecord x:source2", "d:sourceRecord x:source2, x:unknown"))
    assert not result["conforms"]
    assert not result["option_source_evidence"]

@pytest.mark.asyncio
@pytest.mark.parametrize("kind,revision,configuration,expected", [
    ("qm#TestResult", "urn:revision:a", "urn:config:a", True),
    ("rm#Requirement", "urn:revision:a", "urn:config:a", False),
    ("qm#TestResult", "urn:revision:b", "urn:config:a", False),
    ("qm#TestResult", "urn:revision:a", "urn:config:b", False),
    ("qm#TestResult", "urn:revision:a", None, False),
])
async def test_d4_source_lookup_checks_identity_type_and_scope(monkeypatch, kind, revision, configuration, expected):
    import httpx
    from backend.agentic_service import goal_routes, router
    from backend.depo_platform import network

    source = "https://source.invalid/result/one"
    monkeypatch.setattr(router, "_base", lambda service: "http://127.0.0.1:8015/api/v1")
    monkeypatch.setattr(network, "service_bearer_headers", lambda *args, **kwargs: {})

    async def read(client, method, endpoint, **kwargs):
        assert endpoint.startswith("http://127.0.0.1:8015/oslc/resources/uri%3A")
        assert method == "GET"
        assert kwargs["params"]["include_links"]
        namespace = "https://depo.example.org/ceim/decision/1.0/"
        return httpx.Response(200, json={
            "properties": {"rdf_uri": source}, "rdf:type": ["http://open-services.net/ns/" + kind],
            "outgoingLinks": [
                {"predicate": namespace + "applicableRevision", "targetUriIdentity": revision},
                {"predicate": namespace + "configuration", "targetUriIdentity": configuration},
            ],
        })

    monkeypatch.setattr(router, "_bounded_tool_request", read)
    result = await goal_routes._resolve_plm_qm_records(
        [{"source_record_iri": source, "affected_revision_iris": ["urn:revision:a"]}], "urn:config:a"
    )
    assert bool(result) is expected
    if expected:
        assert result[0]["source_record_iri"] == source
        assert len(result[0]["representation_sha256"]) == 64

def test_plm_intake_accepts_issue_before_change_request():
    from pydantic import ValidationError
    from backend.data_pipeline_service.speed_router import PLMEvent

    event = {
        "event_id": "quality-event-one", "standard": "plmxml", "occurred_at": "2026-11-27T00:00:00Z",
        "object_id": "part-one", "revision": "A", "decision_question": "What evidence is available?",
        "records": {},
    }
    issue = PLMEvent.model_validate({**event, "issue_id": "ISSUE-1"})
    assert issue.issue_id == "ISSUE-1" and issue.change_id is None
    assert PLMEvent.model_validate({**event, "change_id": "CR-1"}).issue_id is None
    with pytest.raises(ValidationError, match="source change or quality issue"):
        PLMEvent.model_validate(event)
    projection = {"case_iri": "urn:case:c", "option_iri": "urn:case:o", "turtle": PROJECTION}
    with pytest.raises(ValidationError, match="Link a Change Request"):
        PLMEvent.model_validate({**event, "issue_id": "ISSUE-1", "decision_projection": projection})


@pytest.mark.asyncio
@pytest.mark.parametrize("provider_state", ["current", "changed", "unavailable", "scope_changed"])
async def test_d5_selection_reverifies_signed_oslc_evidence(monkeypatch, provider_state):
    import copy
    from types import SimpleNamespace
    from fastapi import HTTPException
    from backend.agentic_service import goal_routes as routes
    from backend.depo_platform import project_approval

    option_iri = "urn:case:option"
    evidence = {
        "reconciliation_id": "reconciliation", "run_id": "event-run",
        "decision_case": {
            "decision_type": "permanent_correction", "source_provider_id": "plm-provider",
            "source_change_id": "urn:case:cr", "governed_request_id": "local-cr",
            "governed_plan_digest": "b" * 64, "change_order_scope": "event_processing",
            "change_order_number": "CO-EVENT-001",
            "affected_item": {"revision_uri": "urn:case:rev", "configuration": "urn:case:cfg"},
        },
    }
    check = {
        "status": "entailed", "configuration_iri": "urn:case:cfg", "option_iri": option_iri,
        "covered_option_iris": [option_iri], "recorded_option_iris": [option_iri],
        "source_evidence": [{"finding_type": "occurrence", "finding_iri": "urn:case:finding",
                             "source_record_iri": "urn:case:qm"}],
        "resolved_quality_records": [{"representation_sha256": "a" * 64}],
    }
    case_hash = routes._plm_check_fingerprint(evidence)
    check_hash = routes.engine.fingerprint(check)
    retained = {
        "status": "completed", "run_id": "decision-run", "plm_check": check,
        "context": {"plm_decision": True, "reconciliation_id": "reconciliation"},
        "submission_fingerprint": case_hash,
        "rca_signoff": {"case_digest": case_hash, "evidence_digest": check_hash},
    }
    writes = []

    def save(run_id, expected, updated):
        assert run_id == retained["run_id"] and expected == retained
        writes.append(updated)
        return True

    case_reads = []

    async def read_case(reconciliation_id):
        assert reconciliation_id == "reconciliation"
        case_reads.append(reconciliation_id)
        current = copy.deepcopy(evidence)
        if provider_state == "scope_changed" and len(case_reads) == 2:
            current["decision_case"]["governed_plan_digest"] = "c" * 64
        return current

    async def read_qm(references, configuration):
        assert references == check["source_evidence"] and configuration == check["configuration_iri"]
        if provider_state == "unavailable":
            raise TimeoutError
        if provider_state == "changed":
            return [{"representation_sha256": "d" * 64}]
        return check["resolved_quality_records"]

    monkeypatch.setattr(project_approval, "review_actor", lambda *args: "named-reviewer")
    monkeypatch.setattr(routes, "store", SimpleNamespace(get=lambda _: retained, compare_and_put=save))
    monkeypatch.setattr(routes, "_plm_decision_evidence", read_case)
    monkeypatch.setattr(routes, "_resolve_plm_qm_records", read_qm)
    monkeypatch.setattr(routes, "_signed_measurement_comparison", lambda *args: {
        "preferred_record_ids": [option_iri],
        "alternatives": [{"record_id": option_iri, "checks": [{"status": "met"}], "feasible": True}],
    })
    payload = routes.CorrectionSelection(option_iri=option_iri, evidence_digest=check_hash, review_note="Verified")

    if provider_state == "current":
        result = await routes.select_correction(retained["run_id"], payload, None)
        assert len(writes) == 1 and len(case_reads) == 2
        assert result["selected_correction"]["selected_by"] == "named-reviewer"
        assert result["correction_handoff"]["status"] == "awaiting_correction_authorization"
        assert result["correction_handoff"]["event_processing_order_number"] == "CO-EVENT-001"
    else:
        with pytest.raises(HTTPException) as error:
            await routes.select_correction(retained["run_id"], payload, None)
        assert error.value.status_code == 409
        assert not writes
