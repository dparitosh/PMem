import hashlib
from copy import deepcopy
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from backend.data_pipeline_service.app import app
from backend.data_pipeline_service.runner import SparkJobRunner
from backend.data_pipeline_service.scheduler import ScheduledJobSupervisor
from backend.mesh_store import InMemoryRegistry


class WorkflowChangeTestStore(InMemoryRegistry):
    def get(self, key):
        return deepcopy(super().get(key))

    def put(self, key, value):
        return super().put(key, deepcopy(value))


@pytest.fixture(autouse=True)
def isolated_artifact_store(monkeypatch, tmp_path):
    # Synchronous handler-contract tests opt in; production defaults to workers.
    monkeypatch.setenv("DEPO_PIPELINE_EXECUTION_MODE", "inline")
    monkeypatch.setenv("ARTIFACT_STORAGE", str(tmp_path / "artifacts"))
    monkeypatch.setattr("backend.data_pipeline_service.definition_changes.store", WorkflowChangeTestStore())
    monkeypatch.setattr("backend.depo_platform.approval_matrix.configuration", InMemoryRegistry())
    monkeypatch.setattr("backend.data_pipeline_service.router.approval_identity", lambda *args, **kwargs: "test-operator")
    monkeypatch.setattr("backend.data_pipeline_service.router.service_write_identity", lambda *args, **kwargs: "test-author")
    monkeypatch.setattr("backend.data_pipeline_service.speed_router.approval_identity", lambda *args, **kwargs: "test-operator")
    monkeypatch.setattr("backend.data_pipeline_service.router.service_bearer_headers", lambda *args, **kwargs: {"Authorization": "Bearer test-service"})



def authorize_definition_change(client, job_id, version, operation="approve", parameters=None):
    root = "/api/v1/pipeline/jobs/definition-changes"
    identifier = str(uuid4())
    submitted = client.post(root, json={
        "request_id": identifier, "job_id": job_id, "version": version,
        "operation": operation, "reason": "Reviewed workflow fixture", "parameters": parameters or {},
    })
    assert submitted.status_code == 201, submitted.text
    current = submitted.json()
    for action in ("accept", "authorize"):
        result = client.post(f"{root}/{identifier}/change", json={
            "action": action, "expected_revision": current["change_request"]["revision"],
            "expected_plan_digest": current["current_plan_digest"], "reason": "Reviewed workflow fixture",
        })
        assert result.status_code == 200, result.text
        current = result.json()
    return identifier


def approve_definition(client, job_id, version):
    change_id = authorize_definition_change(client, job_id, version)
    return client.post(f"/api/v1/pipeline/jobs/definitions/{job_id}/{version}/approve",
                       json={"change_request_id": change_id})


def test_missing_execution_mode_defaults_to_worker(monkeypatch):
    from backend.data_pipeline_service.router import _worker_execution_enabled
    monkeypatch.delenv("DEPO_PIPELINE_EXECUTION_MODE", raising=False)
    assert _worker_execution_enabled() is True


def test_data_pipeline_service_exposes_ui_ready_transform_contract(monkeypatch):
    def transform(payload, *, correlation_id):
        return {"job_id": "run-1", "status": "completed", "correlation_id": correlation_id, "quality": {"input_records": 2, "rejected_records": 0}, "series": [], "echarts": {"x_axis": [], "series": []}}

    monkeypatch.setattr("backend.data_pipeline_service.router.runner.transform_quality_summary", transform)
    response = TestClient(app).post("/api/v1/pipeline/jobs/transform", json={"records": [{"source_standard": "ReqIF", "canonical_concept": "Requirement"}]})

    assert response.status_code == 200
    assert response.json()["status"] == "completed"
    assert "echarts" in response.json()


def test_data_pipeline_service_rejects_invalid_payload_before_spark():
    response = TestClient(app).post("/api/v1/pipeline/jobs/transform", json={"records": []})

    assert response.status_code == 422


def test_data_pipeline_telemetry_is_available_without_initializing_spark(monkeypatch):
    monkeypatch.setattr("backend.data_pipeline_service.router.runner.telemetry", lambda: {"service": "data-pipeline", "spark": {"spark_initialized": False}, "totals": {"runs": 0}, "recent_runs": []})
    monkeypatch.setattr("backend.data_pipeline_service.router.run_records.telemetry_summary", lambda: {"runs": 0, "records_accepted": 0, "records_rejected": 0, "recent_runs": []})

    response = TestClient(app).get("/api/v1/pipeline/telemetry")

    assert response.status_code == 200
    assert response.json()["spark"]["spark_initialized"] is False
    assert response.json()["durable_job_telemetry"]["runs"] == 0


def test_input_quality_gate_rejects_explicitly_invalid_records_without_spark():
    accepted, rejected = SparkJobRunner._validate_records([
        {"source_standard": "AP242", "canonical_concept": "Part", "validation_status": "valid"},
        {"source_standard": "QIF", "canonical_concept": "Characteristic", "validation_status": "invalid"},
    ])

    assert accepted == [{"source_standard": "AP242", "canonical_concept": "Part", "validation_status": "valid"}]
    assert rejected[0]["rule"] == "validation_status.not_invalid"


def test_data_quality_job_emits_governed_evidence_for_each_quality_dimension(monkeypatch):
    class FakeRow:
        def __init__(self, value): self.value = value
        def asDict(self): return self.value
    class FakeFrame:
        def groupBy(self, *_): return self
        def count(self): return self
        def orderBy(self, *_): return self
        def collect(self): return [FakeRow({"source_standard": "AP242", "canonical_concept": "Part", "validation_status": "valid", "count": 1})]
    class FakeSpark:
        def createDataFrame(self, _): return FakeFrame()
    runner = SparkJobRunner()
    monkeypatch.setattr(runner, "_spark_session", lambda: FakeSpark())

    result = runner.assess_data_quality({"records": [
        {"source_standard": "AP242", "canonical_concept": "Part", "source_id": "part-1", "artifact_id": "sha256:" + "a" * 64},
        {"source_standard": "AP242", "canonical_concept": "Part", "source_id": "part-1", "artifact_id": "sha256:" + "a" * 64},
        {"source_standard": "ReqIF", "canonical_concept": "Requirement", "source_id": "req-1"},
    ]}, correlation_id="quality-test")

    assert result["job_type"] == "data-quality-assessment"
    assert result["output_contract"] == "data-quality-report-v1"
    assert result["quality"]["accepted_records"] == 1
    assert result["quality"]["rejected_records"] == 2
    assert result["quality"]["uniqueness"] < 1
    assert result["quality"]["provenance"] < 1
    assert result["partition_artifacts"]["accepted"]


def test_data_quality_job_definition_is_an_explicit_governed_job(monkeypatch):
    monkeypatch.setattr("backend.data_pipeline_service.job_definitions.store", InMemoryRegistry())
    response = TestClient(app).post("/api/v1/pipeline/jobs/definitions", json={
        "job_id": "engineering-data-quality",
        "name": "Engineering data quality",
        "version": "1.0.0",
        "owner": "data-governance",
        "job_type": "data-quality-assessment",
        "quality_profile": "data-quality-core-v1",
    })
    assert response.status_code == 201
    assert response.json()["output_contract"] == "data-quality-report-v1"


def test_schema_analytics_is_a_retained_spark_data_job(monkeypatch):
    class FakeRow:
        def __init__(self, value): self.value = value
        def asDict(self): return self.value
    class FakeFrame:
        def orderBy(self, *_): return self
        def collect(self): return [FakeRow({"metric": "classes", "value": 4})]
    class FakeSpark:
        def createDataFrame(self, _): return FakeFrame()
    source = __import__("backend.artifact_store", fromlist=["ArtifactStore"]).ArtifactStore().ingest_bytes(
        b'<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"/>', filename="model.xsd", kind="engineering-schema-source", media_type="application/xml"
    )
    monkeypatch.setattr("backend.ingestion_service.schema_conversion.converter.convert", lambda **_: {
        "format": "XSD", "source_kind": "schema", "statistics": {"classes": 4},
        "schema_validation": {"errors": []},
        "artifacts": {"source": source["artifact_id"], "serialization": "sha256:" + "b" * 64, "analytics_profile": "sha256:" + "c" * 64},
        "data_product_draft": {"contract": "schema-analytics-data-product-v1", "artifacts": [source["artifact_id"], "sha256:" + "b" * 64, "sha256:" + "c" * 64], "quality_status": "validated"},
    })
    runner = SparkJobRunner()
    monkeypatch.setattr(runner, "_spark_session", lambda: FakeSpark())

    result = runner.build_schema_analytics_product({"artifact_id": source["artifact_id"]}, correlation_id="schema-product")

    assert result["job_type"] == "schema-analytics-product"
    assert result["output_contract"] == "schema-analytics-data-product-draft-v1"
    assert result["data_product_draft"]["contract"] == "schema-analytics-data-product-v1"
    assert result["counts"]["retained_artifacts"] == 3


def test_schema_analytics_rejects_non_schema_artifacts(monkeypatch):
    source = __import__("backend.artifact_store", fromlist=["ArtifactStore"]).ArtifactStore().ingest_bytes(
        b"not a schema", filename="notes.txt", kind="unstructured-document", media_type="text/plain"
    )
    with pytest.raises(ValueError, match="engineering-schema-source"):
        SparkJobRunner().build_schema_analytics_product({"artifact_id": source["artifact_id"]}, correlation_id="bad-schema")


def test_neo4j_connector_rejects_an_unsupported_spark_runtime(tmp_path, monkeypatch):
    (tmp_path / "RELEASE").write_text("Spark 4.2.0 built for Hadoop", encoding="utf-8")
    monkeypatch.setenv("DEPO_SPARK_NEO4J_PACKAGE", "org.neo4j.connectors:spark:6.0.0-s_2.13")
    monkeypatch.setenv("NEO4J_URI", "neo4j://localhost:7687")
    monkeypatch.setenv("NEO4J_USER", "test")
    monkeypatch.setenv("NEO4J_PASS", "test")

    with pytest.raises(Exception, match="supports Spark 4.0"):
        SparkJobRunner()._neo4j_connector_configuration(tmp_path)


def test_neo4j_spark_connector_accepts_aura_style_credential_names(tmp_path, monkeypatch):
    (tmp_path / "RELEASE").write_text("Spark 4.1.2 built for Hadoop", encoding="utf-8")
    monkeypatch.setenv("DEPO_SPARK_NEO4J_PACKAGE", "org.neo4j.connectors:spark:6.0.0-s_2.13")
    monkeypatch.setenv("NEO4J_URI", "neo4j+s://graph.example")
    monkeypatch.setenv("NEO4J_USERNAME", "aura-user")
    monkeypatch.setenv("NEO4J_PASSWORD", "aura-password")
    monkeypatch.delenv("NEO4J_USER", raising=False)
    monkeypatch.delenv("NEO4J_PASS", raising=False)

    options = SparkJobRunner()._neo4j_connector_configuration(tmp_path)

    assert options["neo4j.authentication.basic.username"] == "aura-user"
    assert options["neo4j.authentication.basic.password"] == "aura-password"


def test_neo4j_spark_connector_supports_explicit_no_auth_mode(tmp_path, monkeypatch):
    (tmp_path / "RELEASE").write_text("Spark 4.1.2 built for Hadoop", encoding="utf-8")
    monkeypatch.setenv("DEPO_SPARK_NEO4J_PACKAGE", "org.neo4j.connectors:spark:6.0.0-s_2.13")
    monkeypatch.setenv("NEO4J_URI", "neo4j://localhost:7687")
    monkeypatch.setenv("NEO4J_AUTH_MODE", "none")
    monkeypatch.delenv("NEO4J_USER", raising=False)
    monkeypatch.delenv("NEO4J_PASS", raising=False)

    options = SparkJobRunner()._neo4j_connector_configuration(tmp_path)

    assert options["neo4j.authentication.type"] == "none"
    assert "neo4j.authentication.basic.username" not in options


def test_versioned_data_job_definition_requires_approval_before_execution(monkeypatch):
    registry = InMemoryRegistry()
    monkeypatch.setattr("backend.data_pipeline_service.job_definitions.store", registry)
    monkeypatch.setattr("backend.data_pipeline_service.run_records.store", InMemoryRegistry())
    monkeypatch.setattr("backend.data_pipeline_service.router.approval_identity", lambda *args, **kwargs: "pipeline-steward")
    monkeypatch.setattr(
        "backend.data_pipeline_service.router.runner.transform_quality_summary",
        lambda payload, *, correlation_id: {"job_id": "run-1", "status": "completed", "correlation_id": correlation_id, "quality": {}, "series": [], "echarts": {}},
    )
    client = TestClient(app)
    definition = {
        "job_id": "qif-quality-summary",
        "name": "QIF quality summary",
        "version": "1.0.0",
        "owner": "data-engineering",
        "job_type": "interactive-quality-summary",
        "quality_profile": "semantic-core-v1",
    }

    created = client.post("/api/v1/pipeline/jobs/definitions", json=definition)
    assert created.status_code == 201
    assert created.json()["lifecycle_state"] == "draft"

    blocked = client.post("/api/v1/pipeline/jobs/definitions/qif-quality-summary/1.0.0/run", json={"records": [{"source_standard": "QIF", "canonical_concept": "Part"}]})
    assert blocked.status_code == 409

    approved = approve_definition(client, "qif-quality-summary", "1.0.0")
    assert approved.status_code == 200, approved.text
    assert approved.json()["approved_by"] == "pipeline-steward"

    completed = client.post("/api/v1/pipeline/jobs/definitions/qif-quality-summary/1.0.0/run", json={"records": [{"source_standard": "QIF", "canonical_concept": "Part"}]})
    assert completed.status_code == 200
    assert completed.json()["configured_job"]["job_id"] == "qif-quality-summary"


def test_data_job_definition_rejects_unknown_executable_type(monkeypatch):
    monkeypatch.setattr("backend.data_pipeline_service.job_definitions.store", InMemoryRegistry())
    response = TestClient(app).post("/api/v1/pipeline/jobs/definitions", json={
        "job_id": "unsafe-job",
        "name": "Unsafe job",
        "version": "1.0.0",
        "owner": "data-engineering",
        "job_type": "arbitrary-python",
        "quality_profile": "semantic-core-v1",
    })

    assert response.status_code == 422
    assert "job_type" in response.json()["detail"]


def test_configured_ceim_job_enforces_standard_allowlist_and_dispatches(monkeypatch):
    monkeypatch.setattr("backend.data_pipeline_service.job_definitions.store", InMemoryRegistry())
    monkeypatch.setattr("backend.data_pipeline_service.run_records.store", InMemoryRegistry())
    monkeypatch.setattr("backend.data_pipeline_service.router.approval_identity", lambda *args, **kwargs: "pipeline-steward")
    monkeypatch.setattr(
        "backend.data_pipeline_service.router.runner.normalize_ceim_batch",
        lambda payload, *, correlation_id, validate: {"job_id": "run-ceim", "status": "completed", "validation": {"conforms": True}, "series": []},
    )
    client = TestClient(app)
    created = client.post("/api/v1/pipeline/jobs/definitions", json={
        "job_id": "ap242-normalize",
        "name": "AP242 normalization",
        "version": "1.0.0",
        "owner": "data-engineering",
        "job_type": "normalize-ceim",
        "quality_profile": "semantic-core-v1",
        "allowed_standards": ["ap242"],
    })
    assert created.status_code == 201
    approve_definition(client, "ap242-normalize", "1.0.0")

    rejected = client.post("/api/v1/pipeline/jobs/definitions/ap242-normalize/1.0.0/run", json={"standard": "qif", "entities": [{"source_type": "Part", "source_id": "1"}]})
    assert rejected.status_code == 422

    completed = client.post("/api/v1/pipeline/jobs/definitions/ap242-normalize/1.0.0/run", json={"standard": "ap242", "entities": [{"source_type": "Part", "source_id": "1"}]})
    assert completed.status_code == 200
    assert completed.json()["configured_job"]["job_type"] == "normalize-ceim"
    assert completed.json()["run_manifest"]["input_manifest"]["payload_digest"].startswith("sha256:")


def test_configured_unstructured_evidence_job_uses_the_governed_run_surface(monkeypatch):
    monkeypatch.setattr("backend.data_pipeline_service.job_definitions.store", InMemoryRegistry())
    monkeypatch.setattr("backend.data_pipeline_service.run_records.store", InMemoryRegistry())
    monkeypatch.setattr("backend.data_pipeline_service.router.approval_identity", lambda *args, **kwargs: "pipeline-steward")
    monkeypatch.setattr(
        "backend.data_pipeline_service.router.runner.validate_unstructured_evidence",
        lambda payload, *, correlation_id: {"job_id": "run-document", "status": "completed", "counts": {"accepted_documents": 1}, "quality": {}, "series": []},
    )
    client = TestClient(app)
    created = client.post("/api/v1/pipeline/jobs/definitions", json={
        "job_id": "document-evidence-check",
        "name": "Document evidence quality check",
        "version": "1.0.0",
        "owner": "knowledge-engineering",
        "job_type": "validate-unstructured-evidence",
        "quality_profile": "semantic-core-v1",
    })
    assert created.status_code == 201
    approve_definition(client, "document-evidence-check", "1.0.0")

    completed = client.post("/api/v1/pipeline/jobs/definitions/document-evidence-check/1.0.0/run", json={
        "artifact_ids": ["sha256:" + "a" * 64],
        "documents": [{"artifact_id": "sha256:" + "a" * 64, "document_id": "doc-1", "chunks": [{"chunk_id": "chunk-1", "content": "A traceable requirement."}]}],
    })
    assert completed.status_code == 200
    assert completed.json()["configured_job"]["job_type"] == "validate-unstructured-evidence"


def test_document_enrichment_job_creates_a_provenance_preserving_graph_proposal(monkeypatch):
    class FakeRow:
        def __init__(self, value): self.value = value
        def asDict(self): return self.value
    class FakeFrame:
        def groupBy(self, *_): return self
        def sum(self, *_): return self
        def orderBy(self, *_): return self
        def collect(self): return [FakeRow({"media_type": "text/plain", "sum(chunk_count)": 2, "sum(token_count)": 4})]
    class FakeSpark:
        def createDataFrame(self, _): return FakeFrame()
    source = __import__("backend.artifact_store", fromlist=["ArtifactStore"]).ArtifactStore().ingest_bytes(
        b"Traceable engineering evidence", filename="evidence.txt", kind="unstructured-document", media_type="text/plain"
    )
    runner = SparkJobRunner()
    monkeypatch.setattr(runner, "_spark_session", lambda: FakeSpark())

    result = runner.enrich_document_evidence({"documents": [{
        "artifact_id": source["artifact_id"], "document_id": "spec-1",
        "chunks": [{"chunk_id": "a", "content": " Motor   cover\ufeff "}, {"chunk_id": "b", "content": "Must be traceable."}],
    }]}, correlation_id="test-correlation")

    assert result["output_contract"] == "document-graph-proposal-v1"
    assert result["counts"]["graph_nodes"] == 3
    assert result["counts"]["graph_relationships"] == 2
    assert result["quality"]["not_performed"] == ["model-based NER", "embedding generation", "graph publication"]
    assert result["quality"]["upstream_ocr_documents"] == 0
    _, proposal_path = __import__("backend.artifact_store", fromlist=["ArtifactStore"]).ArtifactStore().resolve(result["partition_artifacts"]["accepted"])
    proposal = __import__("json").loads(proposal_path.read_text(encoding="utf-8"))
    assert proposal["documents"][0]["chunks"][0]["content"] == "Motor cover"
    assert proposal["documents"][0]["chunks"][0]["content_digest"].startswith("sha256:")
    assert proposal["publication"].startswith("not_attempted")


def test_ocr_evidence_digest_must_match_raw_page_text() -> None:
    valid_text = "REQ-9 shall pass."
    valid = {
        "method": "ocr",
        "provider": "easyocr",
        "pages": [{"page": 1, "method": "ocr", "text": valid_text, "text_digest": "sha256:" + hashlib.sha256(valid_text.encode()).hexdigest()}],
    }
    tampered = {**valid, "pages": [{**valid["pages"][0], "text": "changed"}]}

    assert SparkJobRunner._extraction_evidence_error(valid) is None
    assert "digest" in SparkJobRunner._extraction_evidence_error(tampered).lower()


def test_unstructured_proposal_uses_the_same_ceim_validation_contract(monkeypatch):
    class FakeRow:
        def __init__(self, value): self.value = value
        def asDict(self): return self.value
    class FakeFrame:
        def groupBy(self, *_): return self
        def count(self): return self
        def orderBy(self, *_): return self
        def collect(self): return [FakeRow({"ceim_type": "Document", "count": 1})]
    class FakeSpark:
        def createDataFrame(self, _): return FakeFrame()

    proposal = {
        "contract": "document-graph-proposal-v1",
        "nodes": [
            {"id": "document:spec-1", "type": "Document", "document_id": "spec-1", "artifact_id": "sha256:" + "a" * 64, "media_type": "text/plain"},
            {"id": "document-chunk:spec-1:1", "type": "DocumentChunk", "document_id": "spec-1", "chunk_id": "1", "ordinal": 0, "content_digest": "sha256:" + "b" * 64},
        ],
        "relationships": [{"type": "HAS_CHUNK", "source": "document:spec-1", "target": "document-chunk:spec-1:1"}],
    }
    artifact = __import__("backend.artifact_store", fromlist=["ArtifactStore"]).ArtifactStore().ingest_bytes(
        __import__("json").dumps(proposal).encode("utf-8"), filename="document-proposal.json", kind="document-graph-proposal", media_type="application/json"
    )
    runner = SparkJobRunner()
    monkeypatch.setattr(runner, "_spark_session", lambda: FakeSpark())

    result = runner.normalize_unstructured_ceim({"proposal_artifact_id": artifact["artifact_id"]}, correlation_id="unstructured-ceim")

    assert result["job_type"] == "normalize-unstructured-ceim"
    assert result["input_contract"] == "document-graph-proposal-v1"
    assert result["validation"]["conforms"] is True
    assert result["partition_artifacts"]["accepted"]


def test_document_evidence_workflow_uses_approved_stages_and_artifact_handoffs(monkeypatch):
    from backend.data_pipeline_service import router

    definitions = {
        ("document-validate", "1.0.0"): {"job_id": "document-validate", "version": "1.0.0", "job_type": "validate-unstructured-evidence", "lifecycle_state": "approved", "enabled": True},
        ("document-enrich", "1.0.0"): {"job_id": "document-enrich", "version": "1.0.0", "job_type": "enrich-document-evidence", "lifecycle_state": "approved", "enabled": True},
        ("document-normalize", "1.0.0"): {"job_id": "document-normalize", "version": "1.0.0", "job_type": "normalize-unstructured-ceim", "lifecycle_state": "approved", "enabled": True},
    }
    monkeypatch.setattr(router.job_definitions, "get", lambda job_id, version: definitions.get((job_id, version)))
    calls = []
    def execute(definition, payload, correlation_id):
        calls.append((definition["job_type"], payload))
        accepted = "sha256:" + ("a" if definition["job_type"] == "enrich-document-evidence" else "b") * 64
        return {"status": "completed", "run_manifest": {"run_id": f"{definition['job_id']}-run", "output_manifest": {"partition_artifacts": {"accepted": accepted}}}}
    monkeypatch.setattr(router, "execute_configured_job", execute)

    result = router.execute_document_evidence_workflow({
        "documents": [{"document_id": "d1"}],
        "stages": {
            "validation": {"job_id": "document-validate", "version": "1.0.0"},
            "enrichment": {"job_id": "document-enrich", "version": "1.0.0"},
            "normalization": {"job_id": "document-normalize", "version": "1.0.0"},
        },
    }, correlation_id="workflow-test", actor="pipeline-steward")

    assert result["status"] == "completed"
    assert [job_type for job_type, _ in calls] == ["validate-unstructured-evidence", "enrich-document-evidence", "normalize-unstructured-ceim"]
    assert calls[-1][1]["proposal_artifact_id"] == "sha256:" + "a" * 64
    assert calls[-1][1]["standard"] == "unstructured-evidence"


def test_configured_document_enrichment_job_uses_governed_run_surface(monkeypatch):
    monkeypatch.setattr("backend.data_pipeline_service.job_definitions.store", InMemoryRegistry())
    monkeypatch.setattr("backend.data_pipeline_service.run_records.store", InMemoryRegistry())
    monkeypatch.setattr("backend.data_pipeline_service.router.approval_identity", lambda *args, **kwargs: "pipeline-steward")
    monkeypatch.setattr(
        "backend.data_pipeline_service.router.runner.enrich_document_evidence",
        lambda payload, *, correlation_id: {"job_id": "run-enriched-document", "status": "completed", "counts": {"accepted_documents": 1, "graph_nodes": 2}, "quality": {}, "series": []},
    )
    client = TestClient(app)
    definition = {"job_id": "document-structure", "name": "Document structural enrichment", "version": "1.0.0", "owner": "knowledge-engineering", "job_type": "enrich-document-evidence", "quality_profile": "unstructured-evidence-v1"}
    assert client.post("/api/v1/pipeline/jobs/definitions", json=definition).status_code == 201
    assert approve_definition(client, "document-structure", "1.0.0").status_code == 200
    response = client.post("/api/v1/pipeline/jobs/definitions/document-structure/1.0.0/run", json={"documents": [{"artifact_id": "sha256:" + "a" * 64, "document_id": "spec-1", "chunks": [{"chunk_id": "1", "content": "Evidence"}]}]})
    assert response.status_code == 200
    assert response.json()["configured_job"]["job_type"] == "enrich-document-evidence"
    assert response.json()["run_manifest"]["output_manifest"]["contract"] == "document-graph-proposal-v1"


def test_completed_job_can_replay_its_exact_retained_input(monkeypatch):
    registry = InMemoryRegistry()
    monkeypatch.setattr("backend.data_pipeline_service.job_definitions.store", registry)
    monkeypatch.setattr("backend.data_pipeline_service.run_records.store", InMemoryRegistry())
    monkeypatch.setattr("backend.data_pipeline_service.router.approval_identity", lambda *args, **kwargs: "pipeline-steward")
    calls = []
    def transform(payload, *, correlation_id):
        calls.append(payload)
        return {"job_id": f"run-{len(calls)}", "status": "completed", "correlation_id": correlation_id, "quality": {}, "series": [], "echarts": {}}
    monkeypatch.setattr("backend.data_pipeline_service.router.runner.transform_quality_summary", transform)
    client = TestClient(app)
    definition = {"job_id": "replayable-quality", "name": "Replayable quality", "version": "1.0.0", "owner": "data-engineering", "job_type": "interactive-quality-summary", "quality_profile": "semantic-core-v1"}
    assert client.post("/api/v1/pipeline/jobs/definitions", json=definition).status_code == 201
    assert approve_definition(client, "replayable-quality", "1.0.0").status_code == 200
    first = client.post("/api/v1/pipeline/jobs/definitions/replayable-quality/1.0.0/run", json={"records": [{"source_standard": "QIF", "canonical_concept": "Part"}]})
    assert first.status_code == 200
    assert first.json()["run_manifest"]["input_manifest"]["raw_payload_artifact_id"].startswith("sha256:")
    replay = client.post(f"/api/v1/pipeline/jobs/runs/{first.json()['run_manifest']['run_id']}/replay")
    assert replay.status_code == 200
    assert calls[1]["records"] == calls[0]["records"]
    assert calls[1]["replay_of"] == first.json()["run_manifest"]["run_id"]


def test_rdf_quality_job_is_governed_and_read_only(monkeypatch):
    monkeypatch.setattr("backend.data_pipeline_service.job_definitions.store", InMemoryRegistry())
    monkeypatch.setattr("backend.data_pipeline_service.run_records.store", InMemoryRegistry())
    monkeypatch.setattr("backend.data_pipeline_service.router.approval_identity", lambda *args, **kwargs: "pipeline-steward")
    monkeypatch.setattr(
        "backend.data_pipeline_service.router.runner.rdf_quality_statistics",
        lambda payload, *, correlation_id: {"job_id": "rdf-1", "status": "completed", "counts": {"triples_examined": 2}, "quality": {"publication": "not_attempted"}},
    )
    client = TestClient(app)
    definition = {"job_id": "rdf-quality", "name": "RDF quality", "version": "1.0.0", "owner": "data-engineering", "job_type": "rdf-quality-statistics", "quality_profile": "semantic-core-v1"}
    assert client.post("/api/v1/pipeline/jobs/definitions", json=definition).status_code == 201
    assert approve_definition(client, "rdf-quality", "1.0.0").status_code == 200
    response = client.post("/api/v1/pipeline/jobs/definitions/rdf-quality/1.0.0/run", json={"artifact_id": "sha256:" + "b" * 64})
    assert response.status_code == 200
    assert response.json()["configured_job"]["job_type"] == "rdf-quality-statistics"
    assert response.json()["quality"]["publication"] == "not_attempted"


def test_rdf_deduplicate_job_is_governed_and_retains_partitions(monkeypatch):
    monkeypatch.setattr("backend.data_pipeline_service.job_definitions.store", InMemoryRegistry())
    monkeypatch.setattr("backend.data_pipeline_service.run_records.store", InMemoryRegistry())
    monkeypatch.setattr(
        "backend.data_pipeline_service.router.runner.rdf_deduplicate_serialize",
        lambda payload, *, correlation_id: {
            "job_id": "rdf-normalized-1", "job_type": "rdf-deduplicate-serialize", "status": "quality_warning",
            "counts": {"triples_examined": 4, "distinct_triples": 2, "duplicate_triples": 1, "malformed_lines": 1},
            "quality": {"publication": "not_attempted; canonical publication approval is required"},
            "partition_artifacts": {"accepted": "sha256:" + "a" * 64, "rejected": "sha256:" + "b" * 64},
        },
    )
    client = TestClient(app)
    definition = {"job_id": "rdf-canonicalize", "name": "RDF canonicalization", "version": "1.0.0", "owner": "data-engineering", "job_type": "rdf-deduplicate-serialize", "quality_profile": "semantic-core-v1"}
    assert client.post("/api/v1/pipeline/jobs/definitions", json=definition).status_code == 201
    assert approve_definition(client, "rdf-canonicalize", "1.0.0").status_code == 200
    response = client.post("/api/v1/pipeline/jobs/definitions/rdf-canonicalize/1.0.0/run", json={"artifact_id": "sha256:" + "c" * 64})
    assert response.status_code == 200
    body = response.json()
    assert body["configured_job"]["job_type"] == "rdf-deduplicate-serialize"
    assert body["run_manifest"]["output_manifest"]["contract"] == "canonical-ntriples-v1"
    assert body["run_manifest"]["output_manifest"]["partition_artifacts"]["accepted"].startswith("sha256:")


def test_speed_path_is_idempotent_and_reconciles_through_ceim_without_graph_write(monkeypatch):
    from types import SimpleNamespace
    from backend.data_pipeline_service import speed_path
    monkeypatch.setattr(speed_path, "sources", InMemoryRegistry())
    monkeypatch.setattr(speed_path, "events", InMemoryRegistry())
    monkeypatch.setattr(speed_path, "reconciliations", InMemoryRegistry())
    fake_contract = SimpleNamespace(
        version="0.1.0",
        mapping_pack=lambda standard: {"digest": "sha256:mapping"},
        normalize_entity=lambda *, standard, record: {"id": record["id"], "ceim_type": "Part"},
        normalize_relationship=lambda *, standard, record: record,
        validate_projection=lambda *, entities, relationships: {"conforms": True, "triple_count": len(entities) + len(relationships)},
    )
    monkeypatch.setattr(speed_path, "contract", fake_contract)
    client = TestClient(app)
    source = {"source_id": "plm-events", "name": "PLM changes", "owner": "engineering", "allowed_standards": ["ap242"], "max_lateness_seconds": 3600}
    assert client.post("/api/v1/pipeline/speed/sources", json=source).status_code == 201
    assert client.post("/api/v1/pipeline/speed/sources/plm-events/approve", json={}).status_code == 200
    event = {"event_id": "event-1", "source_id": "plm-events", "standard": "ap242", "occurred_at": "2026-09-04T10:00:00+00:00", "records": {"entities": [{"id": "part-1"}], "relationships": []}}
    captured = client.post("/api/v1/pipeline/speed/events", json=event)
    assert captured.status_code == 202
    assert client.post("/api/v1/pipeline/speed/events", json=event).json()["idempotent"] is True
    reconciled = client.post("/api/v1/pipeline/speed/reconciliations", json={"event_ids": ["event-1"]})
    assert reconciled.status_code == 202
    assert reconciled.json()["status"] == "ready_for_approved_publication"
    assert reconciled.json()["publication"].startswith("not_attempted")



def test_schedule_is_configured_after_a_compatible_retained_run(monkeypatch):
    monkeypatch.setattr("backend.data_pipeline_service.job_definitions.store", InMemoryRegistry())
    monkeypatch.setattr("backend.data_pipeline_service.run_records.store", InMemoryRegistry())
    monkeypatch.setattr("backend.data_pipeline_service.router.approval_identity", lambda *args, **kwargs: "pipeline-steward")
    monkeypatch.setattr("backend.data_pipeline_service.router.runner.transform_quality_summary", lambda payload, *, correlation_id: {"status": "completed", "quality": {"input_records": 1, "accepted_records": 1, "rejected_records": 0}, "duration_ms": 1})
    client = TestClient(app)
    definition = {"job_id": "scheduled-quality", "name": "Scheduled quality", "version": "1.0.0", "owner": "data-engineering", "job_type": "interactive-quality-summary", "quality_profile": "semantic-core-v1"}
    assert client.post("/api/v1/pipeline/jobs/definitions", json=definition).status_code == 201
    assert approve_definition(client, "scheduled-quality", "1.0.0").status_code == 200
    run = client.post("/api/v1/pipeline/jobs/definitions/scheduled-quality/1.0.0/run", json={"records": [{"source_standard": "QIF", "canonical_concept": "Part"}]})
    assert run.status_code == 200
    schedule = {"replay_run_id": run.json()["run_manifest"]["run_id"], "interval_seconds": 60,
                "retry_policy": {"max_attempts": 2, "backoff_seconds": 1}}
    change_id = authorize_definition_change(client, "scheduled-quality", "1.0.0", "schedule", schedule)
    configured = client.post("/api/v1/pipeline/jobs/definitions/scheduled-quality/1.0.0/schedule",
                             json={**schedule, "change_request_id": change_id})
    assert configured.status_code == 200
    assert configured.json()["schedule"]["replay_run_id"] == run.json()["run_manifest"]["run_id"]


def test_scheduler_replays_due_input_with_bounded_retry(monkeypatch):
    definitions = InMemoryRegistry()
    runs = InMemoryRegistry()
    monkeypatch.setattr("backend.data_pipeline_service.job_definitions.store", definitions)
    monkeypatch.setattr("backend.data_pipeline_service.run_records.store", runs)
    prior = {"run_id": "seed-run", "job_id": "scheduled-quality", "job_version": "1.0.0", "started_at": "2000-01-01T00:00:00+00:00", "input_manifest": {"raw_payload_artifact_id": "sha256:" + "a" * 64}}
    runs.put("seed-run", prior)
    definitions.put("scheduled-quality:1.0.0", {"job_id": "scheduled-quality", "version": "1.0.0", "lifecycle_state": "approved", "enabled": True, "schedule": {"replay_run_id": "seed-run", "interval_seconds": 60}, "retry_policy": {"max_attempts": 2, "backoff_seconds": 1}})
    monkeypatch.setattr("backend.data_pipeline_service.scheduler.run_records.replay_payload", lambda record: {"records": [{"source_standard": "QIF", "canonical_concept": "Part"}], "replay_of": record["run_id"]})
    calls = []
    supervisor = ScheduledJobSupervisor(lambda definition, payload, correlation_id: calls.append((definition, payload, correlation_id)) or {"status": "completed"})
    supervisor.scan_once()
    assert len(calls) == 1
    assert calls[0][1]["replay_of"] == "seed-run"


def test_scheduler_skips_execution_when_another_worker_owns_the_job(monkeypatch):
    from contextlib import contextmanager

    class LockedRegistry(InMemoryRegistry):
        @contextmanager
        def advisory_lock(self, key):
            yield False

    definitions = LockedRegistry()
    monkeypatch.setattr("backend.data_pipeline_service.job_definitions.store", definitions)
    definitions.put("scheduled-quality:1.0.0", {
        "job_id": "scheduled-quality", "version": "1.0.0", "lifecycle_state": "approved", "enabled": True,
        "schedule": {"replay_run_id": "seed-run", "interval_seconds": 60},
    })
    calls = []
    ScheduledJobSupervisor(lambda *args: calls.append(args)).scan_once()
    assert calls == []


def test_completed_run_records_partition_and_gated_checkpoint_evidence(monkeypatch):
    from backend.data_pipeline_service import run_records

    monkeypatch.setattr(run_records, "store", InMemoryRegistry())
    definition = {
        "job_id": "checkpoint-quality", "version": "1.0.0", "job_type": "interactive-quality-summary",
        "input_contract": "quality-records-v1",
    }
    record = run_records.start(definition, {
        "records": [{"source_standard": "PLMXML", "canonical_concept": "Part"}],
        "source_system": "Teamcenter",
        "checkpoint": {"offset": 10}, "next_checkpoint": {"offset": 11},
    }, correlation_id="checkpoint-test")
    completed = run_records.complete(record, {
        "status": "completed", "quality": {"accepted_records": 1},
        "standard": "plmxml",
        "mapping": "sha256:" + "b" * 64,
        "validation": {"conforms": True},
        "partition_artifacts": {"accepted": "sha256:" + "a" * 64, "rejected": None},
    })
    output = completed["output_manifest"]
    assert completed["source_standard"] == "plmxml"
    assert completed["source_system"] == "Teamcenter"
    assert output["source_standard"] == "plmxml"
    assert output["source_system"] == "Teamcenter"
    assert output["mapping_digest"].startswith("sha256:")
    assert output["validation_status"] == "conforms"
    assert output["checkpoint_candidate"] == {"offset": 11}
    assert output["checkpoint_state"] == "awaiting_approved_publication"
    assert output["partition_artifacts"]["accepted"].startswith("sha256:")

    published = run_records.publication_succeeded(completed, {"status": "published", "ontology_id": "ceim-qif"})
    assert published["checkpoint"] == {"offset": 11}
    assert published["output_manifest"]["checkpoint_state"] == "advanced"
    assert published["output_manifest"]["publication_digest"].startswith("sha256:")
    assert run_records.publication_succeeded(published, {"status": "published", "ontology_id": "ceim-qif"}) == published


def test_worker_mode_queues_without_executing_spark_in_http_request(monkeypatch):
    from backend.data_pipeline_service import job_definitions, run_records

    monkeypatch.setenv("DEPO_PIPELINE_EXECUTION_MODE", "worker")
    monkeypatch.setattr(job_definitions, "store", InMemoryRegistry())
    monkeypatch.setattr(run_records, "store", InMemoryRegistry())
    monkeypatch.setattr("backend.data_pipeline_service.router.approval_identity", lambda *args, **kwargs: "operator")
    definition = {
        "job_id": "queued-quality", "name": "Queued quality", "version": "1.0.0", "owner": "data-engineering",
        "job_type": "interactive-quality-summary", "quality_profile": "semantic-core-v1", "enabled": True,
        "lifecycle_state": "approved", "input_contract": "quality-records-v1", "output_contract": "quality-summary-v1",
    }
    job_definitions.store.put("queued-quality:1.0.0", definition)
    called = []
    monkeypatch.setattr("backend.data_pipeline_service.router.runner.transform_quality_summary", lambda *args, **kwargs: called.append(True))

    response = TestClient(app).post("/api/v1/pipeline/jobs/definitions/queued-quality/1.0.0/run", json={
        "records": [{"source_standard": "qif", "canonical_concept": "Part"}],
    })

    assert response.status_code == 200
    assert response.json()["status"] == "queued"
    assert response.json()["run"]["status"] == "queued"
    assert called == []


def test_worker_claim_heartbeat_and_retry_are_durable(monkeypatch):
    from backend.data_pipeline_service import run_records

    registry = InMemoryRegistry()
    monkeypatch.setattr(run_records, "store", registry)
    definition = {"job_id": "leased-job", "version": "1.0.0", "job_type": "interactive-quality-summary", "input_contract": "records-v1"}
    queued = run_records.enqueue(definition, {"records": [{"source_standard": "qif", "canonical_concept": "Part"}]}, correlation_id="lease-test")
    claimed = run_records.claim_next(worker_id="worker-1", lease_seconds=60)
    assert claimed["run_id"] == queued["run_id"]
    assert claimed["status"] == "running"
    assert claimed["attempt"] == 1
    renewed = run_records.heartbeat(claimed, worker_id="worker-1", lease_seconds=60)
    assert renewed["lease"]["heartbeat_at"]
    retried = run_records.requeue(renewed, message="temporary failure", backoff_seconds=1)
    assert retried["status"] == "queued"
    assert retried["last_error"] == "temporary failure"


@pytest.mark.parametrize("semantic_job_type",["validate-semantic-batch","connector-ceim-normalize"])
def test_publish_run_uses_canonical_api_before_advancing_checkpoint(monkeypatch,semantic_job_type):
    import json
    import httpx
    from backend.artifact_store import ArtifactStore
    from backend.data_pipeline_service import run_records

    registry = InMemoryRegistry()
    monkeypatch.setattr(run_records, "store", registry)
    artifact = ArtifactStore().ingest_bytes(
        json.dumps({
            "representation": "normalized-ceim-v1", "ceim_version": "0.1.0", "standard": "qif",
            "entities": [], "relationships": [],
        }).encode(),
        filename="accepted.json", kind="accepted-semantic-partition", media_type="application/json",
    )
    registry.put("publish-run", {
        "run_id": "publish-run", "job_type": semantic_job_type, "status": "completed",
        "checkpoint": {"offset": 1},
        "output_manifest": {
            "partition_artifacts": {"accepted": artifact["artifact_id"]},
            "checkpoint_candidate": {"offset": 2}, "checkpoint_state": "awaiting_approved_publication",
        },
    })

    class FakeClient:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, url, **kwargs):
            return httpx.Response(200, request=httpx.Request("POST", url), json={"status": "published", "ontology_id": "qif"})

    monkeypatch.setattr("backend.data_pipeline_service.router.httpx.AsyncClient", FakeClient)
    # Exercise the publication primitive; CR/CO enforcement is covered in test_pipeline_change_lifecycle.
    import asyncio
    from backend.data_pipeline_service.router import _publish_job_run_locked
    from starlette.requests import Request
    response = asyncio.run(_publish_job_run_locked("publish-run", {
        "approved_by": "pipeline-steward", "semantic_release": {"asset_id": "ceim", "version": "0.1.0", "lifecycle_status": "approved"},
    }, Request({"type": "http", "headers": []}), "pipeline-steward"))
    assert response["checkpoint"] == {"offset": 2}
    assert response["output_manifest"]["checkpoint_state"] == "advanced"


def test_publish_run_records_success_when_no_checkpoint_is_required(monkeypatch):
    """A bounded semantic batch has no stream offset to advance."""
    import json
    import httpx
    from backend.artifact_store import ArtifactStore
    from backend.data_pipeline_service import run_records

    registry = InMemoryRegistry()
    monkeypatch.setattr(run_records, "store", registry)
    artifact = ArtifactStore().ingest_bytes(
        json.dumps({
            "representation": "normalized-ceim-v1", "ceim_version": "0.1.0", "standard": "qif",
            "entities": [], "relationships": [],
        }).encode(),
        filename="accepted-without-checkpoint.json", kind="accepted-semantic-partition", media_type="application/json",
    )
    registry.put("batch-run", {
        "run_id": "batch-run", "job_type": "validate-semantic-batch", "status": "completed",
        "output_manifest": {"partition_artifacts": {"accepted": artifact["artifact_id"]}},
    })

    class FakeClient:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, url, **kwargs):
            return httpx.Response(200, request=httpx.Request("POST", url), json={"status": "published", "ontology_id": "qif"})

    monkeypatch.setattr("backend.data_pipeline_service.router.httpx.AsyncClient", FakeClient)
    # Exercise the publication primitive; CR/CO enforcement is covered in test_pipeline_change_lifecycle.
    import asyncio
    from backend.data_pipeline_service.router import _publish_job_run_locked
    from starlette.requests import Request
    response = asyncio.run(_publish_job_run_locked("batch-run", {
        "approved_by": "pipeline-steward", "semantic_release": {"asset_id": "ceim", "version": "0.1.0", "lifecycle_status": "approved"},
    }, Request({"type": "http", "headers": []}), "pipeline-steward"))
    assert response["output_manifest"]["checkpoint_state"] == "not_applicable"
    assert response["output_manifest"]["publication"]["status"] == "published"


def test_publish_run_reconciles_gateway_error_from_durable_graph_receipt(monkeypatch):
    import json
    import httpx
    from backend.artifact_store import ArtifactStore
    from backend.data_pipeline_service import run_records

    registry = InMemoryRegistry()
    monkeypatch.setattr(run_records, "store", registry)
    artifact = ArtifactStore().ingest_bytes(
        json.dumps({"representation": "normalized-ceim-v1", "ceim_version": "0.1.0", "standard": "qif", "entities": [], "relationships": []}).encode(),
        filename="accepted-reconcile.json", kind="accepted-semantic-partition", media_type="application/json",
    )
    registry.put("reconcile-run", {
        "run_id": "reconcile-run", "job_type": "validate-semantic-batch", "status": "completed",
        "output_manifest": {"partition_artifacts": {"accepted": artifact["artifact_id"]}, "checkpoint_candidate": {"offset": 3}, "checkpoint_state": "awaiting_approved_publication"},
    })

    class FakeClient:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, url, **kwargs):
            return httpx.Response(503, request=httpx.Request("POST", url), text="gateway unavailable")
        async def get(self, url, **kwargs):
            return httpx.Response(200, request=httpx.Request("GET", url), json={"publication_id": "reconcile-run", "status": "published", "resources": 3})

    monkeypatch.setattr("backend.data_pipeline_service.router.httpx.AsyncClient", FakeClient)
    # Exercise the publication primitive; CR/CO enforcement is covered in test_pipeline_change_lifecycle.
    import asyncio
    from backend.data_pipeline_service.router import _publish_job_run_locked
    from starlette.requests import Request
    response = asyncio.run(_publish_job_run_locked("reconcile-run", {
        "approved_by": "pipeline-steward", "semantic_release": {"asset_id": "ceim", "version": "0.1.0", "lifecycle_status": "approved"},
    }, Request({"type": "http", "headers": []}), "pipeline-steward"))
    assert response["checkpoint"] == {"offset": 3}
    assert response["output_manifest"]["publication"]["reconciled_after_gateway_error"] is True


def test_job_definition_write_requires_key_and_ignores_spoofed_owner(monkeypatch):
    from backend.depo_platform.authorization import service_write_identity
    monkeypatch.setattr("backend.data_pipeline_service.router.service_write_identity", service_write_identity)
    monkeypatch.setenv("AUTH_MODE", "token")
    monkeypatch.setenv("DATA_JOB_APPROVAL_TOKEN", "definition-test-key")
    monkeypatch.setenv("DATA_JOB_APPROVAL_TOKEN_ACTOR", "verified-author")
    monkeypatch.delenv("DATA_JOB_APPROVAL_TOKEN_EXPIRES_AT", raising=False)
    monkeypatch.delenv("DEPO_TOKEN_EXPIRES_AT", raising=False)
    monkeypatch.setattr("backend.data_pipeline_service.job_definitions.store", InMemoryRegistry())
    client = TestClient(app)
    payload = {"job_id":"authenticated-quality", "name":"Quality", "version":"1.0.0", "owner":"spoofed", "job_type":"data-quality-assessment", "quality_profile":"data-quality-core-v1"}
    assert client.post("/api/v1/pipeline/jobs/definitions", json=payload).status_code == 403
    response = client.post("/api/v1/pipeline/jobs/definitions", json=payload, headers={"Authorization":"Bearer definition-test-key"})
    assert response.status_code == 201
    assert response.json()["owner"] == "verified-author"
    assert client.post("/api/v1/pipeline/jobs/definitions", json=payload, headers={"Authorization":"Bearer definition-test-key"}).status_code == 409

def test_data_job_identity_profile_is_allowlisted_and_uses_the_authenticated_actor(monkeypatch):
    import backend.data_pipeline_service.router as routes
    calls=[]
    def identity(request,payload,*,token_env):
        calls.append((payload,token_env));return 'registered-actor'
    monkeypatch.setattr(routes,'approval_identity',identity)
    client=TestClient(app)
    for profile in ('DATA_JOB_EXECUTION_TOKEN','DATA_JOB_APPROVAL_TOKEN','CEIM_PUBLISH_APPROVAL_TOKEN'):
        response=client.get('/api/v1/pipeline/jobs/execution-identity',params={'profile':profile})
        assert response.status_code==200 and response.json()['actor']=='registered-actor'
        assert calls[-1]==({},profile)
    count=len(calls)
    assert client.get('/api/v1/pipeline/jobs/execution-identity?profile=ADMIN_API_KEY').status_code==422
    assert len(calls)==count


def test_inline_run_is_not_reclaimed_by_in_memory_worker(monkeypatch):
    from backend.data_pipeline_service import run_records
    registry = InMemoryRegistry()
    monkeypatch.setattr(run_records, "store", registry)
    registry.put("inline-run", {"run_id": "inline-run", "status": "running"})
    assert run_records.claim_next(worker_id="queue-worker") is None
    assert registry.get("inline-run") == {"run_id": "inline-run", "status": "running"}


def test_governed_submission_reuses_run_and_rejects_changed_input(monkeypatch):
    monkeypatch.setenv("DEPO_PIPELINE_EXECUTION_MODE", "worker")
    monkeypatch.setattr("backend.data_pipeline_service.run_records.store", InMemoryRegistry())
    definition = {
        "job_id": "semantic-test", "version": "1.0.0", "job_type": "validate-semantic-batch",
        "input_contract": "normalized-ceim-v1", "lifecycle_state": "approved", "enabled": True,
    }
    monkeypatch.setattr("backend.data_pipeline_service.job_definitions.get", lambda *args: definition)
    client = TestClient(app)
    endpoint = "/api/v1/pipeline/jobs/definitions/semantic-test/1.0.0/run"
    payload = {
        "representation": "normalized-ceim-v1", "standard": "ap242",
        "source_system": "PLM", "idempotency_key": "same-source-submission",
    }
    first = client.post(endpoint, json=payload)
    duplicate = client.post(endpoint, json=payload)
    changed = client.post(endpoint, json={**payload, "source_system": "other"})
    assert first.status_code == duplicate.status_code == 200
    assert duplicate.json()["idempotent"] is True
    assert first.json()["run_manifest"]["run_id"] == duplicate.json()["run_manifest"]["run_id"]
    assert changed.status_code == 409
    definition["enabled"] = False
    recovered = client.post(endpoint, json=payload)
    assert recovered.status_code == 200
    assert recovered.json()["run_manifest"]["run_id"] == first.json()["run_manifest"]["run_id"]
    assert client.post(endpoint, json={**payload, "idempotency_key": "new-submission"}).status_code == 409


def test_governed_worker_reads_its_retained_input_without_permitting_replay(monkeypatch):
    from backend.data_pipeline_service import run_records, worker
    from backend.ingestion_service import import_change

    monkeypatch.setattr(run_records, "store", InMemoryRegistry())
    monkeypatch.setattr(worker.worker_status, "put", lambda *args, **kwargs: None)
    monkeypatch.setattr(worker.runner, "health", lambda: {})
    monkeypatch.setattr(worker.runner, "shutdown", lambda: None)
    definition = {
        "job_id": "reviewed-import", "version": "1.0.0", "job_type": "interactive-quality-summary",
        "input_contract": "records-v1", "lifecycle_state": "approved", "enabled": True,
    }
    monkeypatch.setattr(worker.job_definitions, "get", lambda *args: definition)
    verified = []
    monkeypatch.setattr(import_change, "validate_governed_dispatch",
                        lambda change_id, definition, payload, *, existing_run: verified.append((change_id, existing_run)))
    monkeypatch.setattr(worker.runner, "transform_quality_summary", lambda payload, **kwargs: {
        "status": "completed", "quality": {"input_records": len(payload["records"])},
    })
    signals = []
    monkeypatch.setattr(worker.signal, "signal", lambda event, handler: signals.append(handler))

    def stop_after_attempt(event, record, error=None):
        if event in {"pipeline_run_completed", "pipeline_run_execution_failed"}:
            signals[0]()

    monkeypatch.setattr(worker, "log_run_event", stop_after_attempt)
    change_id = str(uuid4())
    queued = run_records.enqueue(definition, {
        "import_change_id": change_id, "import_plan_digest": "a" * 64,
        "records": [{"source_standard": "ap242", "canonical_concept": "Part"}],
    }, correlation_id="governed-worker-test")

    with pytest.raises(ValueError, match="Start a new change"):
        run_records.replay_payload(queued)
    worker.run()
    assert verified == [(change_id, True)]
    assert run_records.get(queued["run_id"])["status"] == "completed"


def test_file_bound_and_canonical_jobs_require_co_even_without_representation(monkeypatch):
    from backend.data_pipeline_service import run_records

    monkeypatch.setattr(run_records, "store", InMemoryRegistry())
    client = TestClient(app)
    base = "/api/v1/pipeline/jobs/definitions"
    for job_id, payload in (
        ("semantic-source-validation", {"standard": "ap242"}),
        ("custom-file-validation", {"source_file_id": str(uuid4()), "standard": "qif"}),
    ):
        response = client.post(f"{base}/{job_id}/1.0.0/run", json=payload)
        assert response.status_code == 409
        assert "authorized governed import CO" in response.json()["detail"]
