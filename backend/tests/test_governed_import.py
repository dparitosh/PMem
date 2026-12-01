from fastapi.testclient import TestClient

from backend.ceim.ap242_adapter import ap242_to_ceim_batch
from backend.ceim.contract import contract
from backend.ingestion_service.app import app
from backend.ingestion_service.governed_import import profile_for_filename
from backend.ingestion_service.governed_import import governed_import
from backend.tests.test_ap242_mbd import AP242_PART21
import asyncio
import pytest
from unittest.mock import Mock


def test_governed_instance_profiles_are_extension_bound():
    assert profile_for_filename("design.stp") == "ap242-step-mbd"
    assert profile_for_filename("design.step") == "ap242-step-mbd"
    assert profile_for_filename("design.stpx") == "ap242-step-mbd"
    assert profile_for_filename("requirements.reqif") == "reqif"
    assert profile_for_filename("inspection.qif") == "qif"
    assert profile_for_filename("ebom.plmxml") == "plmxml"


def test_disallowed_standard_is_rejected_before_a_run_is_queued(monkeypatch):
    class Response:
        status_code=200; is_error=False
        def json(self): return {'job_id':'semantic-source-validation','version':'1.0.0','lifecycle_state':'approved','enabled':True,'allowed_standards':['ap242']}
    post=Mock(side_effect=AssertionError('A disallowed run was queued'))
    retain=Mock(side_effect=AssertionError('A disallowed source was retained'))
    monkeypatch.setattr(governed_import, 'retain_source', retain)
    class Client:
        def __init__(self,**kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self,*args): pass
        async def get(self,*args,**kwargs): return Response()
        async def post(self,*args,**kwargs): return post(*args,**kwargs)
    monkeypatch.setattr('backend.ingestion_service.governed_import.httpx.AsyncClient',Client)
    monkeypatch.setattr('backend.depo_platform.network.service_bearer_headers',lambda *args,**kwargs:{})
    monkeypatch.setattr(governed_import,'normalize',lambda **kwargs:{'standard':'sysml-v1','entities':[],'relationships':[],'source_artifact_id':'fixture'})
    with pytest.raises(ValueError,match='does not allow sysml-v1'):
        asyncio.run(governed_import.run_job(filename='model.xmi',content=b'fixture',job_id='semantic-source-validation',job_version='1.0.0'))
    post.assert_not_called()
    retain.assert_not_called()


def test_ap242_step_profile_normalizes_to_a_valid_ceim_batch():
    batch = ap242_to_ceim_batch(AP242_PART21, filename="pump.stp")
    assert batch["standard"] == "ap242"
    assert batch["source_summary"]["geometry"] >= 1
    assert batch["source_summary"]["geometric_tolerances"] == 1
    assert contract.validate_projection(entities=batch["entities"], relationships=batch["relationships"])["conforms"] is True


def test_legacy_instance_adapters_receive_the_ceim_version_at_job_submission(monkeypatch):
    monkeypatch.setattr(governed_import, 'retain_source', lambda **kwargs: {'artifact_id': 'sha256:' + 'a' * 64})
    class Response:
        status_code = 200
        is_error = False
        text = ""
        def json(self): return {"configured_job": {"job_id": "semantic-source-validation"}, "run_manifest": {"run_id": "run-reqif"}}

    class Client:
        def __init__(self, **_kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_args): pass
        async def get(self, _url, **kwargs):
            class Definition(Response):
                def json(self): return {'job_id':'semantic-source-validation','version':'1.0.0','lifecycle_state':'approved','enabled':True,'allowed_standards':['reqif']}
            return Definition()
        async def post(self, _url, *, json):
            assert json["standard"] == "reqif"
            assert json["ceim_version"] == contract.version
            assert json["approved_by"] == "governed-ingestion-service"
            return Response()

    monkeypatch.setattr("backend.ingestion_service.governed_import.httpx.AsyncClient", Client)
    monkeypatch.setattr('backend.depo_platform.network.service_bearer_headers',lambda *args,**kwargs:{})
    import asyncio
    result = asyncio.run(governed_import.run_job(
        filename="requirements.reqif",
        content=b'<REQ-IF xmlns="http://www.omg.org/spec/ReqIF/20110401/reqif.xsd"><CORE-CONTENT><REQ-IF-CONTENT><SPEC-OBJECTS><SPEC-OBJECT IDENTIFIER="R-1" LONG-NAME="Requirement" /></SPEC-OBJECTS></REQ-IF-CONTENT></CORE-CONTENT></REQ-IF>',
        job_id="semantic-source-validation", job_version="1.0.0",
    ))
    assert result["run_manifest"]["run_id"] == "run-reqif"


def test_legacy_governed_import_endpoint_requires_a_cr_and_only_stages(monkeypatch):
    from backend.depo_platform import authorization

    monkeypatch.setenv("INGESTION_WRITE_TOKEN", "test-ingestion-token")
    monkeypatch.setattr(authorization, "approval_identity", lambda *args, **kwargs: "requester")
    change_id = "12345678-1234-4123-8123-123456789abc"

    async def stage(identifier, actor, filename, content, **kwargs):
        assert (identifier, actor, filename, content) == (change_id, "requester", "ebom.plmxml", b"<PLMXML/>")
        assert kwargs["source_system"] == "Teamcenter"
        return {"status": "staged", "task_id": identifier}

    monkeypatch.setattr("backend.ingestion_service.tracked_import.stage_governed_content", stage)
    client = TestClient(app)
    endpoint = "/api/v1/governed-import"
    options = {"headers": {"Authorization": "Bearer test-ingestion-token"},
               "files": {"file": ("ebom.plmxml", b"<PLMXML/>", "application/xml")}}
    assert client.post(endpoint, **options).status_code == 409
    response = client.post(endpoint, data={"source_system": "Teamcenter", "change_id": change_id}, **options)
    assert response.status_code == 200
    assert response.json() == {"status": "staged", "task_id": change_id}


def test_disabled_job_recovers_existing_submission_without_retaining_source(monkeypatch):
    from hashlib import sha256
    from uuid import NAMESPACE_URL, uuid5

    submission_id = "12345678-1234-4123-8123-123456789abc"
    content = b"original source"
    retain = Mock(side_effect=AssertionError("Receipt recovery wrote an artifact"))
    monkeypatch.setattr(governed_import, "retain_source", retain)
    monkeypatch.setattr(governed_import, "normalize", lambda **kwargs: {
        "standard": "ap242", "profile": "ap242-step-mbd",
        "entities": [], "relationships": [], "source_summary": {},
    })
    monkeypatch.setattr("backend.depo_platform.network.service_bearer_headers", lambda *args, **kwargs: {})

    class Response:
        status_code = 200
        is_error = False
        def __init__(self, payload):
            self.payload = payload
        def json(self):
            return self.payload

    class Client:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def get(self, *args, **kwargs):
            return Response({"job_id": "semantic-source-validation", "version": "1.0.0",
                             "lifecycle_state": "approved", "enabled": False, "allowed_standards": ["ap242"]})
        async def post(self, url, *, json):
            assert url.endswith("/run?receipt_only=true")
            assert json["idempotency_key"] == submission_id
            assert json["artifact_ids"] == ["sha256:" + sha256(content).hexdigest()]
            assert json["source_file_id"] == str(uuid5(NAMESPACE_URL, "eif:governed-import:" + submission_id))
            return Response({"status": "queued", "run_manifest": {"run_id": "retained-run"}})

    monkeypatch.setattr("backend.ingestion_service.governed_import.httpx.AsyncClient", Client)
    result = asyncio.run(governed_import.run_job(
        filename="part.step", content=content, job_id="semantic-source-validation",
        job_version="1.0.0", submission_id=submission_id,
    ))
    assert result["run_manifest"]["run_id"] == "retained-run"
    retain.assert_not_called()
