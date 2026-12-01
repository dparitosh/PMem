from __future__ import annotations

import threading
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.Services import document_job_service, document_processor, documents_api
from backend.Services.document_job_service import DocumentJobService
from backend.Services.workflow_artifact_service import WorkflowArtifactService


def test_semantic_proposals_extract_requirements_and_parameters() -> None:
    result = document_processor.extract_semantic_proposals(
        "REQ-101 The bearing shall operate at 3000 rpm. Temperature must remain below 85 °C.",
        "doc-1",
    )

    types = {entity["entity_type"] for entity in result["entities"]}
    assert types == {"Requirement", "Parameter"}
    assert result["requires_human_approval"] is True
    assert result["committed"] is False
    assert all(entity["mapping_proposal"]["status"] == "proposed" for entity in result["entities"])


def test_pdf_native_text_falls_back_to_optional_ocr(monkeypatch, tmp_path) -> None:
    sample = tmp_path / "scan.pdf"
    sample.write_bytes(b"pdf")

    monkeypatch.setattr(document_processor, "_native_pdf_pages", lambda _path: (1, []))
    monkeypatch.setattr(document_processor, "_extract_pdf_ocr", lambda _path, **_kwargs: {
        "provider": "easyocr", "text": "OCR requirement text",
        "pages": [{"page": 1, "text": "OCR requirement text", "method": "ocr", "confidence": 0.9}],
    })

    assert "OCR requirement text" in document_processor._extract_pdf_text(sample)


def test_ocr_evidence_preserves_page_provenance(monkeypatch, tmp_path) -> None:
    sample = tmp_path / "scan.pdf"
    sample.write_bytes(b"pdf")
    monkeypatch.setattr(document_processor, "_native_pdf_pages", lambda _path: (1, []))
    monkeypatch.setattr(document_processor, "_extract_pdf_ocr", lambda _path, **_kwargs: {
        "provider": "easyocr",
        "text": "[Page 1 OCR]\nREQ-9 shall pass.",
        "pages": [{"page": 1, "text": "REQ-9 shall pass.", "method": "ocr", "provider": "easyocr", "confidence": 0.91, "text_digest": "sha256:test"}],
    })

    extracted = document_processor.extract_text_from_file(sample)

    assert extracted["extraction"]["provider"] == "easyocr"
    assert extracted["extraction"]["pages"][0]["confidence"] == 0.91


def test_mixed_pdf_uses_ocr_only_for_pages_without_native_text(monkeypatch, tmp_path) -> None:
    sample = tmp_path / "mixed.pdf"
    sample.write_bytes(b"pdf")
    captured = {}
    monkeypatch.setattr(document_processor, "_native_pdf_pages", lambda _path: (
        2, [{"page": 1, "text": "Native", "method": "native", "confidence": 1.0}],
    ))
    def fake_ocr(_path, *, page_indices=None):
        captured["page_indices"] = page_indices
        text = "Scanned"
        return {"provider": "easyocr", "text": text, "pages": [{"page": 2, "text": text, "method": "ocr", "provider": "easyocr", "confidence": 0.8, "text_digest": "sha256:" + document_processor.hashlib.sha256(text.encode()).hexdigest()}]}
    monkeypatch.setattr(document_processor, "_extract_pdf_ocr", fake_ocr)

    extracted = document_processor.extract_text_from_file(sample)

    assert captured["page_indices"] == [2]
    assert extracted["extraction"]["method"] == "hybrid"
    assert "[Page 1]" in extracted["text"] and "[Page 2 OCR]" in extracted["text"]


def test_document_job_writes_durable_result_and_proposal_artifacts(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(WorkflowArtifactService, "ARTIFACT_ROOT", tmp_path / "artifacts")
    monkeypatch.setenv("ARTIFACT_STORAGE", str(tmp_path / "content-addressed"))
    task_id = "document-job-1"
    WorkflowArtifactService.ensure_task(task_id, "document.unstructured")
    DocumentJobService._write_state(task_id, {
        "task_id": task_id,
        "status": "queued",
        "stage": "queued",
        "created_at": DocumentJobService._now(),
    })
    fake_result = {
        "summary": {"total_files": 1, "successfully_processed": 1, "failed_processing": 0},
        "processing_results": [{
            "status": "success",
            "semantic_proposals": {"entities": [{"entity_type": "Requirement"}]},
        }],
    }
    monkeypatch.setattr(document_job_service, "process_documents_batch", lambda *args, **kwargs: fake_result)

    DocumentJobService._run(task_id, [str(tmp_path / "retained.txt")], None, threading.Event())

    status = DocumentJobService.get_status(task_id)
    manifest = WorkflowArtifactService.get_manifest(task_id)
    assert status["status"] == "completed"
    paths = {artifact["path"] for artifact in manifest["artifacts"]}
    assert "reports/processing_result.json" in paths
    assert "reports/semantic_proposals.json" in paths
    assert "reports/unstructured_evidence.json" in paths
    assert "reports/unstructured_quality.json" in paths
    assert status["result"]["evidence_artifact_id"].startswith("sha256:")
    assert all(artifact["sha256"] for artifact in manifest["artifacts"])


def test_document_job_cancel_is_durable(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(WorkflowArtifactService, "ARTIFACT_ROOT", tmp_path / "artifacts")
    task_id = "document-job-cancel"
    WorkflowArtifactService.ensure_task(task_id, "document.unstructured")
    DocumentJobService._write_state(task_id, {
        "task_id": task_id,
        "status": "queued",
        "stage": "queued",
        "created_at": DocumentJobService._now(),
    })

    class Future:
        def cancel(self):
            return True

    monkeypatch.setitem(DocumentJobService._futures, task_id, Future())

    state = DocumentJobService.cancel(task_id)

    assert state["status"] == "cancelled"
    assert DocumentJobService._read_state(task_id)["cancel_requested"] is True


def test_document_job_api_requires_co_before_dispatch(monkeypatch, tmp_path) -> None:
    import asyncio
    import pytest
    from fastapi import HTTPException
    from backend.artifact_store import ArtifactStore
    from backend.depo_platform import approval_matrix, authorization
    from backend.depo_platform.request_bodies import MergeChangeCommand
    from backend.ingestion_service import import_change
    from backend.mesh_store import InMemoryRegistry

    monkeypatch.setattr(WorkflowArtifactService, "ARTIFACT_ROOT", tmp_path / "artifacts")
    monkeypatch.setenv("ARTIFACT_STORAGE", str(tmp_path / "content-addressed"))
    monkeypatch.setattr(documents_api, "TEMP_UPLOAD_DIR", str(tmp_path / "temp"))
    monkeypatch.setattr(documents_api, "_require_document_processor", lambda: {"available": True})
    monkeypatch.setattr(approval_matrix, "configuration", InMemoryRegistry())
    monkeypatch.setattr(import_change, "store", InMemoryRegistry())
    monkeypatch.setattr(authorization, "approval_identity", lambda *args, **kwargs: "requester")
    captured = {}

    def fake_submit(cls, retained_paths, source_artifacts, **kwargs):
        captured["retained_paths"] = retained_paths
        captured["source_artifacts"] = source_artifacts
        return {"task_id": kwargs["task_id"], "status": "queued"}

    monkeypatch.setattr(DocumentJobService, "submit", classmethod(fake_submit))
    app = FastAPI()
    app.include_router(documents_api.router, prefix="/api/v1")
    client = TestClient(app)
    files = {"files": ("requirements.txt", b"REQ-1 The bearing shall rotate.", "text/plain")}
    route = "/api/v1/documents/jobs"
    assert client.post(route, files=files).status_code == 409
    task_id = import_change.draft("requirements.txt", "requester")["task_id"]
    staged = client.post(route, files=files, data={"change_id": task_id})
    assert staged.status_code == 202, staged.text
    assert staged.json()["status"] == "staged"
    assert not captured

    def act(previous, action):
        return asyncio.run(import_change.command(task_id, MergeChangeCommand(
            action=action, expected_revision=previous["change_request"]["revision"],
            expected_plan_digest=previous["current_plan_digest"], reason="Reviewed",
        ), "reviewer"))

    request = import_change.submit(task_id, "requester", "Review document")
    with pytest.raises(HTTPException):
        act(request, "execute")
    assert not captured
    approved = act(act(request, "accept"), "authorize")
    executing = act(approved, "execute")
    assert executing["receipt"]["status"] == "queued"
    assert Path(captured["retained_paths"][0]).read_bytes().startswith(b"REQ-1")
    artifact = ArtifactStore().ingest_bytes(b"{}", filename="evidence.json", kind="document-evidence")
    monkeypatch.setattr(DocumentJobService, "get_status", lambda _: {
        "task_id": task_id, "status": "completed", "source_artifacts": captured["source_artifacts"],
        "result": {"evidence_artifact_id": artifact["artifact_id"]},
    })
    verified = act(executing, "reconcile")
    assert verified["change_request"]["state"] == "executed"
    assert verified["receipt"]["evidence_artifact_id"] == artifact["artifact_id"]


def test_direct_document_indexing_routes_are_retired() -> None:
    app = FastAPI()
    app.include_router(documents_api.router, prefix="/api/v1")
    client = TestClient(app)

    response = client.post("/api/v1/documents/upload", files={"files": ("requirements.txt", b"REQ-1", "text/plain")})

    assert response.status_code == 410
    assert "retired" in response.json()["detail"]
