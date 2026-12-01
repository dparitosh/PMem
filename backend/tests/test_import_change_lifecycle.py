"""Import CR/CO does not write until exact native authority is established."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import asyncio
import pytest
from fastapi import HTTPException
from backend.mesh_store import InMemoryRegistry
from backend.ingestion_service import import_change as change
from backend.depo_platform import approval_matrix
from backend.depo_platform.request_bodies import MergeChangeCommand

@pytest.fixture
def setup(monkeypatch):
    monkeypatch.setattr(change,'store',InMemoryRegistry('import-change-test'))
    monkeypatch.setattr(approval_matrix,'configuration',InMemoryRegistry('matrix-test'))
    task={'task_id':'import-a','filename':'assembly.xml','status':'ready_for_commit','committing':False,
          'parsed_rows':[{'name':'Bearing'}],'auto_schema':{'nodes':[]},'stats':{'ontology_mapping':'parts'},'workflow_id':'instances'}
    calls=[]
    async def commit(identifier):
        change.require_dispatch(identifier,task,task['auto_schema']);calls.append(identifier)
        task.update(status='processing',committing=True)
    fake=SimpleNamespace(_task_snapshot_path=lambda identifier:Path(identifier+'.json'),_read_status_task=lambda identifier:task,get_status=lambda identifier:deepcopy(task),
        _restore_task=lambda identifier:task,_persist_task=lambda identifier:None,commit_import=commit)
    monkeypatch.setattr(change,'service',lambda:fake)
    return task,calls

def act(action):
    current=change.view('import-a')
    return asyncio.run(change.command('import-a',MergeChangeCommand(action=action,expected_revision=current['change_request']['revision'],expected_plan_digest=current['current_plan_digest'],reason='Reviewed'),'reviewer'))

def authorize():
    change.submit('import-a','requester','Review assembly load');act('accept');act('authorize')

def test_execution_requires_authorized_co(setup):
    change.submit('import-a','requester','Review assembly load')
    with pytest.raises(HTTPException):act('execute')
    assert setup[1]==[]
    act('accept');act('authorize');result=act('execute')
    assert result['change_request']['state']=='executing' and setup[1]==['import-a']
    with pytest.raises(HTTPException):act('execute')
    assert setup[1]==['import-a']

def test_changed_rows_block_load_and_allow_cancellation(setup):
    authorize();setup[0]['parsed_rows'][0]['name']='Shaft'
    with pytest.raises(HTTPException):act('execute')
    assert not setup[1]
    assert act('cancel')['change_request']['state']=='cancelled'

def test_background_rechecks_configuration(setup):
    authorize();act('execute')
    setup[0]['auto_schema']['nodes']=['Changed']
    with pytest.raises(ValueError):change.require_dispatch('import-a',setup[0],setup[0]['auto_schema'])

def test_reconciliation_uses_native_receipt_not_queue_acceptance(setup):
    authorize();act('execute')
    assert act('reconcile')['change_request']['state']=='executing'
    setup[0].update(status='completed',committing=False,result={'nodes_created':1})
    assert act('reconcile')['change_request']['state']=='executed'
    assert setup[1]==['import-a']

def test_partial_or_unknown_load_is_never_certified(setup):
    authorize();act('execute')
    setup[0].update(status='outcome_unknown',committing=False)
    assert act('reconcile')['change_request']['state']=='needs_recovery'
    with pytest.raises(HTTPException):act('execute')
    setup[0].update(status='completed',result={'incomplete_relationships':['HAS_PART']})
    assert act('reconcile')['change_request']['state']=='needs_recovery'

def test_direct_importer_guard_rejects_missing_co(setup):
    with pytest.raises(HTTPException):change.require_dispatch('import-a',setup[0],setup[0]['auto_schema'])
    with pytest.raises(HTTPException):change.submit('../outside','reviewer','Invalid scope')


def test_cancelled_order_is_not_current_authorization(setup):
    authorize()
    assert not act('cancel')['authorization_valid']


def test_changed_native_receipt_is_not_current_evidence(setup):
    authorize();act('execute')
    setup[0].update(status='completed',committing=False,result={'nodes_created':1})
    assert act('reconcile')['authorization_valid']
    setup[0]['result']['nodes_created']=2
    assert not change.view('import-a')['authorization_valid']


def test_skipped_relationships_do_not_become_a_complete_receipt(setup):
    authorize();act('execute')
    setup[0].update(status='completed',committing=False,result={'nodes_created':1,'relationships_skipped':1})
    assert act('reconcile')['change_request']['state']=='executing'
    assert not change.view('import-a')['already_applied']


def test_draft_binds_one_source_and_preserves_identity_on_submit(setup):
    task, calls = setup
    identifier = change.draft('', 'requester')['task_id']
    assert change.load(identifier)['change_request']['state'] == 'draft'
    assert not calls
    with pytest.raises(HTTPException) as failure:
        change.bind_source(identifier, 'other', 'assembly.xml', 'original', 'ont', 'parts', {})
    assert failure.value.status_code == 403
    change.bind_source(identifier, 'requester', 'assembly.xml', 'original', 'ont', 'parts', {})
    change.bind_source(identifier, 'requester', 'assembly.xml', 'original', 'ont', 'parts', {})
    with pytest.raises(HTTPException) as failure:
        change.bind_source(identifier, 'requester', 'assembly.xml', 'changed', 'ont', 'parts', {})
    assert failure.value.status_code == 409
    task['source_sha256'] = 'changed'
    with pytest.raises(HTTPException) as failure:
        change.submit(identifier, 'requester', 'Review assembly')
    assert failure.value.status_code == 409
    task.update(source_sha256='original', task_id=identifier)
    result = change.submit(identifier, 'requester', 'Review assembly')
    assert result['change_request']['request_id'] == identifier
    assert result['change_request']['state'] == 'submitted'
    assert result['change_request']['plan']['source']['sha256'] == 'original'
    assert not calls


def test_governed_source_stages_on_exact_draft_without_dispatch(setup, monkeypatch):
    from hashlib import sha256
    from unittest.mock import Mock
    from fastapi.testclient import TestClient
    from backend.ingestion_service import tracked_import
    from backend.ingestion_service.app import app
    from backend.ingestion_service.governed_import import governed_import

    monkeypatch.setenv("INGESTION_WRITE_TOKEN", "staging-test-token")
    monkeypatch.setattr(tracked_import, "approval_identity", lambda *args, **kwargs: "requester")
    monkeypatch.setattr(governed_import, "normalize", lambda **kwargs: {
        "standard": "ap242", "profile": "ap242-step-mbd", "source_summary": {"entities": 1},
    })
    retain = Mock(side_effect=lambda **kwargs: {
        "artifact_id": "sha256:" + sha256(kwargs["content"]).hexdigest(),
    })
    dispatch = Mock(side_effect=AssertionError("Staging dispatched a run"))
    monkeypatch.setattr(governed_import, "retain_source", retain)
    monkeypatch.setattr(governed_import, "run_job", dispatch)

    identifier = change.draft("", "requester")["task_id"]
    endpoint = f"/api/v1/import/changes/{identifier}/governed-source"
    fields = {"job_id": "semantic-source-validation", "job_version": "1.0.0", "configuration_id": "a" * 64}
    client = TestClient(app)

    def stage(content, data):
        return client.post(endpoint, headers={"Authorization": "Bearer staging-test-token"},
                           data=data, files={"file": ("part.step", content)})

    first = stage(b"original", fields)
    assert first.status_code == 200, first.text
    assert stage(b"original", fields).status_code == 200
    assert stage(b"changed", fields).status_code == 409
    assert stage(b"original", {**fields, "configuration_id": "b" * 64}).status_code == 409
    retain.assert_called_once()
    dispatch.assert_not_called()
    staged = change.load(identifier)["change_request"]
    assert staged["state"] == "draft"
    assert staged["plan"]["source"]["governed_scope"] == first.json()["source"]
    from backend.artifact_store import ArtifactStore
    monkeypatch.setattr(ArtifactStore, "__init__", lambda self: None)
    monkeypatch.setattr(ArtifactStore, "resolve", lambda self, artifact_id: ({}, None))
    workflow = {"job_id": fields["job_id"], "version": fields["job_version"], "enabled": True}
    configuration = {"configuration_id": fields["configuration_id"]}
    review = Mock(return_value=(workflow, configuration))
    monkeypatch.setattr(governed_import, "review_scope", review)
    submitted = change.submit(identifier, "requester", "Review staged standards import")
    request = submitted["change_request"]
    assert request["state"] == "submitted"
    assert request["plan"]["workflow_sha256"] == change.digest(workflow)
    assert request["plan"]["configuration_sha256"] == change.digest(configuration)

    def command(action, current):
        return asyncio.run(change.command(identifier, MergeChangeCommand(
            action=action, expected_revision=current["change_request"]["revision"],
            expected_plan_digest=current["current_plan_digest"], reason="Reviewed"
        ), "reviewer"))

    workflow["name"] = "Changed after submission"
    with pytest.raises(HTTPException) as blocked:
        command("accept", submitted)
    assert blocked.value.status_code == 409
    workflow.pop("name")
    accepted = command("accept", submitted)
    assert accepted["change_request"]["state"] == "accepted"
    authorized = command("authorize", accepted)
    assert authorized["authorization_valid"]
    assert authorized["change_request"]["order"]["operation"] == "run_governed_import"
    dispatch.assert_not_called()

    async def run(task_id, change_request, *, recover_only=False):
        dispatch.side_effect = None
        dispatch(task_id, recover_only)
        return {"run_id": "retained-run", "status": "completed" if recover_only else "queued"}

    from backend.ingestion_service.governed_import import GovernedRunNotFound

    async def lost_dispatch(task_id, change_request, *, recover_only=False):
        if recover_only:
            raise GovernedRunNotFound
        raise TimeoutError("Dispatch result was lost")

    monkeypatch.setattr(change, "governed_run", lost_dispatch)
    with pytest.raises(TimeoutError):
        command("execute", authorized)
    unknown = change.view(identifier)
    assert unknown["change_request"]["state"] == "needs_recovery"
    recovered = command("reconcile", unknown)
    assert recovered["change_request"]["state"] == "authorized"
    assert recovered["authorization_valid"]
    assert recovered["change_request"]["order"] == authorized["change_request"]["order"]

    monkeypatch.setattr(change, "governed_run", run)
    executing = command("execute", recovered)
    assert executing["change_request"]["state"] == "executing"
    assert executing["receipt"]["status"] == "queued"

    from backend.oslc_service.change_control import normalize
    from backend.oslc_service.change_dossier import import_load_dossier

    def dossier():
        record = change.load(identifier)
        summary = normalize("import_changes", record)
        return import_load_dossier(record, summary, f"/oslc/change-control/records/import_changes/{identifier}")

    assert dossier()["run_status"] == "queued"
    assert dossier()["publication_receipt_retained"] is False

    from uuid import NAMESPACE_URL, uuid5
    from backend.data_pipeline_service import semantic_configuration
    monkeypatch.setattr(semantic_configuration, "get_configuration", lambda _: configuration)
    scope = first.json()["source"]
    payload = {
        "representation": "normalized-ceim-v1", "standard": scope["standard"],
        "idempotency_key": identifier, "import_plan_digest": executing["current_plan_digest"],
        "source_file_id": str(uuid5(NAMESPACE_URL, "eif:governed-import:" + identifier)),
        "artifact_ids": [scope["artifact_id"]], "configuration_id": scope["configuration_id"],
    }
    change.validate_governed_dispatch(identifier, workflow, payload)
    with pytest.raises(HTTPException) as blocked:
        change.validate_governed_dispatch(identifier, workflow, {**payload, "entities": [{"id": "injected"}]})
    assert blocked.value.status_code == 409

    verified = command("reconcile", executing)
    assert verified["change_request"]["state"] == "executed"
    assert verified["receipt"]["run_id"] == "retained-run"
    assert dossier()["run_status"] == "completed"
    assert dossier()["publication_receipt_retained"] is False
    assert dispatch.call_count == 2


def test_import_approval_matrix_waits_for_all_reviewers_and_authorizers(setup):
    policy = deepcopy(approval_matrix.DEFAULT)
    policy["separate_requester"] = True
    policy["distinct_stage_actors"] = True
    policy["stages"][0].update(mode="ALL", members=["reviewer-1", "reviewer-2"])
    policy["stages"][1].update(mode="ALL", members=["authorizer-1", "authorizer-2"])
    approval_matrix.configuration.put("approval-matrix:current", policy)
    identifier = "import-a"
    change.submit(identifier, "requester", "Review assembly import")

    def sign(action, actor):
        current = change.view(identifier)
        return asyncio.run(change.command(identifier, MergeChangeCommand(
            action=action, expected_revision=current["change_request"]["revision"],
            expected_plan_digest=current["current_plan_digest"], reason="Reviewed",
        ), actor))

    assert sign("accept", "reviewer-1")["change_request"]["state"] == "submitted"
    assert sign("accept", "reviewer-2")["change_request"]["state"] == "accepted"
    pending = sign("authorize", "authorizer-1")
    assert pending["change_request"]["state"] == "accepted"
    assert pending["change_request"]["order"] is None
    assert sign("authorize", "authorizer-2")["authorization_valid"] is True


def test_schema_set_stages_all_members_on_one_change_without_registration(setup, monkeypatch):
    import json
    from hashlib import sha256
    from unittest.mock import AsyncMock
    from fastapi.testclient import TestClient
    from backend.artifact_store import ArtifactStore
    from backend.depo_platform import authorization
    from backend.ingestion_service import router as ingestion
    from backend.ingestion_service.app import app

    monkeypatch.setenv("INGESTION_WRITE_TOKEN", "schema-stage-test")
    monkeypatch.setattr(authorization, "approval_identity", lambda *args, **kwargs: "requester")
    registration = AsyncMock(side_effect=AssertionError("Staging must not register an ontology"))
    monkeypatch.setattr(ingestion.engineering_workflow, "run", registration)
    retained = []
    monkeypatch.setattr(ArtifactStore, "__init__", lambda self: None)

    def ingest(self, content, **kwargs):
        identifier = "sha256:" + sha256(content).hexdigest()
        retained.append((kwargs["filename"], identifier))
        return {"artifact_id": identifier}

    monkeypatch.setattr(ArtifactStore, "ingest_bytes", ingest)
    identifier = change.draft("", "requester")["task_id"]
    dependencies = ["PLMXMLClassificationSchema.xsd", "PLMXMLMPMSchema.xsd",
                    "PLMXMLPDMSchema.xsd", "PLMXMLQualitySchema.xsd"]
    fields = {"change_id": identifier, "ontology_name": "Teamcenter", "prefix": "splm",
              "dependency_paths": json.dumps(dependencies)}
    def schema_body(*names):
        includes = "".join(f'<xs:include schemaLocation="{name}"/>' for name in names)
        return f'<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">{includes}</xs:schema>'.encode()

    root_content = schema_body(*dependencies)
    companion_content = schema_body()
    files = [("file", ("PLMXMLSchema.xsd", root_content))] + [
        ("dependencies", (name, companion_content)) for name in dependencies
    ]
    client = TestClient(app)

    def post(data):
        return client.post("/api/v1/engineering-workflows", data=data, files=files,
                           headers={"Authorization": "Bearer schema-stage-test"})

    other = change.draft("", "requester")["task_id"]
    unsafe = post({**fields, "change_id": other,
                   "dependency_paths": json.dumps(["../one.xsd", *dependencies[1:]])})
    assert unsafe.status_code == 422
    assert not retained
    missing = client.post("/api/v1/engineering-workflows",
        data={**fields, "dependency_paths": json.dumps(dependencies[:-1])}, files=files[:-1],
        headers={"Authorization": "Bearer schema-stage-test"})
    assert missing.status_code == 422 and "missing schema dependency" in missing.json()["detail"]
    assert not retained
    first = post(fields)
    assert first.status_code == 200, first.text
    staged = first.json()
    assert staged["status"] == "staged" and staged["source"]["prefix"] == "splm"
    assert len(staged["source"]["members"]) == 5
    assert post(fields).status_code == 200
    alias = "/api/v1/ontology/upload"
    headers = {"Authorization": "Bearer schema-stage-test"}
    denied = client.post(alias, data={**fields, "change_id": "", "generation_type": "owl"},
                         files=files, headers=headers)
    assert denied.status_code == 409
    matching = client.post(alias, data={**fields, "generation_type": "owl"}, files=files, headers=headers)
    assert matching.status_code == 200
    assert matching.json() == staged
    assert len(retained) == 5
    assert post({**fields, "prefix": "other"}).status_code == 409
    assert change.load(identifier)["change_request"]["state"] == "draft"
    registration.assert_not_awaited()

    class Member:
        def __init__(self, content):
            self.content = content

        def read_bytes(self):
            return self.content

    content_by_id = {"sha256:" + sha256(data).hexdigest(): data
                     for data in (root_content, companion_content)}
    monkeypatch.setattr(ArtifactStore, "resolve", lambda self, artifact_id: ({}, Member(content_by_id[artifact_id])))
    current = change.submit(identifier, "requester", "Review Teamcenter schema set")

    def act_schema(action, previous):
        return asyncio.run(change.command(identifier, MergeChangeCommand(
            action=action, expected_revision=previous["change_request"]["revision"],
            expected_plan_digest=previous["current_plan_digest"], reason="Reviewed",
        ), "reviewer"))

    with pytest.raises(HTTPException):
        act_schema("execute", current)
    approved = act_schema("authorize", act_schema("accept", current))
    assert approved["authorization_valid"]
    assert approved["change_request"]["order"]["operation"] == "register_schema_ontology"
    registration.side_effect = None
    registration.return_value = {"status": "registered", "ontology_registration": {
        "ontology_id": "teamcenter-ontology", "prefix": "splm", "artifact_id": "sha256:" + "a" * 64,
    }}
    executed = act_schema("execute", approved)
    assert executed["already_applied"]
    assert executed["receipt"]["ontology_id"] == "teamcenter-ontology"
    assert registration.call_args.kwargs["content"] == root_content
    assert registration.call_args.kwargs["schema_files"] == {name: companion_content for name in dependencies}
    assert registration.call_args.kwargs["publish"] is False

    from backend.oslc_service.change_control import normalize
    from backend.oslc_service.change_dossier import import_load_dossier
    record = change.load(identifier)
    summary = normalize("import_changes", record)
    dossier = import_load_dossier(record, summary, "/oslc/change-control/records/import_changes/" + identifier)
    assert summary["execution_state"] == "Ontology registered"
    assert dossier["registration_receipt_retained"]
    assert not dossier["publication_receipt_retained"]
    assert len(dossier["baseline"]["members"]) == 5


def test_source_only_schema_registration_reuses_one_version_per_co(monkeypatch, tmp_path):
    from uuid import uuid4
    from backend.Services.ontology_upload_manager import OntologyUploadManager

    monkeypatch.setattr(OntologyUploadManager, "ONTOLOGY_STORAGE_DIR", tmp_path / "ontology")
    change_id = str(uuid4())
    content = b'<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:test"/>'
    kwargs = dict(file_content=content, filename="source.xsd", ontology_name="Source schema",
                  prefix="splm", file_type="xsd", generation_type="as_is", change_id=change_id)
    first = OntologyUploadManager.save_ontology_file(**kwargs)
    duplicate = OntologyUploadManager.save_ontology_file(**kwargs)
    assert first["status"] == duplicate["status"] == "success"
    assert (first["ontology_id"], first["version"]) == (duplicate["ontology_id"], duplicate["version"])
    assert first["metadata"]["semantic_artifacts_status"] == "source_registered"
    changed = OntologyUploadManager.save_ontology_file(**{**kwargs, "file_content": content + b" "})
    assert changed["status"] == "error"
