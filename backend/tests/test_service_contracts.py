from fastapi.testclient import TestClient

from backend.qif.app import app as qif_app
from backend.eif_platform.service_runtime import create_service_app


def test_service_factory_emits_openapi_303() -> None:
    assert create_service_app(title="Contract test", version="1.0.0").openapi()["openapi"] == "3.0.3"


def test_qif_service_exposes_odata_metadata(tmp_path, monkeypatch) -> None:
    # The app lifespan takes the exclusive QIF queue lock. Use a private task
    # store so the test neither collides with nor recovers tasks of a running
    # QIF service that owns the repository's uploads/qif_workflows.
    from backend.qif.task_service import task_service
    monkeypatch.setattr(task_service, "root", tmp_path / "qif_workflows")
    task_service.root.mkdir()
    with TestClient(qif_app) as client:
        response = client.get("/odata/$metadata")
    assert response.status_code == 200
    assert 'Version="4.0"' in response.text
