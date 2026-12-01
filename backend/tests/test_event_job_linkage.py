import pytest
from fastapi import HTTPException
from backend.mesh_store import InMemoryRegistry
from backend.tests.test_speed_path_recovery import setup,envelope
from backend.data_pipeline_service import event_jobs as jobs,speed_path as speed,run_records,job_definitions,event_change

@pytest.fixture
def linked(setup,monkeypatch):
 monkeypatch.setattr(jobs,'ArtifactStore',speed.ArtifactStore);monkeypatch.setenv('ARTIFACT_STORAGE',str(speed.ArtifactStore().root));monkeypatch.setattr(run_records,'store',InMemoryRegistry());monkeypatch.setattr(job_definitions,'store',InMemoryRegistry())
 from backend.depo_platform import approval_matrix
 monkeypatch.setattr(event_change, 'store', InMemoryRegistry())
 monkeypatch.setattr(approval_matrix, 'configuration', InMemoryRegistry())
 job_definitions.store.put('validate:1.0.0',{'job_id':'validate','version':'1.0.0','name':'Validate source changes','job_type':'validate-semantic-batch','lifecycle_state':'approved','enabled':True,'input_contract':'source-ceim-batch-v1'})
 speed.capture_event(envelope(),'capture-owner');review=speed.reconcile(['event-one'],'capture-owner')
 return review

def propose(review, **overrides):
    return event_change.propose(review['reconciliation_id'], overrides.get('job_id', 'validate'), '1.0.0',
                                overrides.get('digest', speed._digest(review)), 'execution-owner')


def act(current, action):
    from backend.depo_platform.request_bodies import MergeChangeCommand
    return event_change.command(current['preview_id'], MergeChangeCommand(
        action=action, expected_revision=current['change_request']['revision'],
        expected_plan_digest=current['current_plan_digest'], reason='Reviewed event scope',
    ), 'reviewer', 'request-one')


def execute(review):
    return act(act(act(propose(review), 'accept'), 'authorize'), 'execute')


def test_only_authorized_co_can_queue_event_processing(linked):
    submitted = propose(linked)
    assert propose(linked)['preview_id'] == submitted['preview_id']
    assert not run_records.store.all()
    with pytest.raises(HTTPException):
        act(submitted, 'execute')
    authorized = act(act(submitted, 'accept'), 'authorize')
    assert authorized['authorization_valid']
    assert not run_records.store.all()
    executing = act(authorized, 'execute')
    first = run_records.get(executing['receipt']['run_id'])
    assert first['status'] == 'queued'
    assert first['input_manifest']['event_review_id'] == linked['reconciliation_id']
    assert first['input_manifest']['event_change_id'] == submitted['preview_id']
    assert first['input_manifest']['event_plan_digest'] == submitted['current_plan_digest']
    with pytest.raises(ValueError, match='Start a new change'):
        run_records.replay_payload(first)
    evidence = jobs.lineage(speed.reconciliations.get(linked['reconciliation_id']))
    assert evidence['linked'] and evidence['run_id'] == first['run_id']
    assert not evidence['publication_verified']
    assert len(run_records.store.all()) == 1


@pytest.mark.parametrize('change',['disabled','digest','source','tamper'])
def test_invalid_current_scope_is_rejected_before_queueing(linked,change):
 if change=='disabled':job_definitions.store.put('validate:1.0.0',{**job_definitions.get('validate','1.0.0'),'enabled':False})
 if change=='source':speed.sources.put('plm-events',{**speed.sources.get('plm-events'),'enabled':False})
 if change=='tamper':
  event=speed.events.get('event-one');_,path=jobs.ArtifactStore().resolve(event['artifact_id']);path.write_text('{}')
 with pytest.raises(HTTPException):propose(linked,**({'digest':'sha256:'+'0'*64} if change=='digest' else {}))
 assert not run_records.store.all()

def test_lost_binding_write_recovers_the_same_queued_job(linked, monkeypatch):
    authorized = act(act(propose(linked), 'accept'), 'authorize')
    original = speed.reconciliations.put
    monkeypatch.setattr(speed.reconciliations, 'put', lambda *args: (_ for _ in ()).throw(RuntimeError('lost persistence')))
    with pytest.raises(RuntimeError):
        act(authorized, 'execute')
    monkeypatch.setattr(speed.reconciliations, 'put', original)
    recovered = act(event_change.view(authorized['preview_id']), 'reconcile')
    assert recovered['receipt']['run_id'] == next(iter(run_records.store.all().values()))['run_id']
    assert len(run_records.store.all()) == 1


def test_unlinked_event_publication_cannot_use_a_publication_key_only(linked,monkeypatch):
 from fastapi.testclient import TestClient
 from backend.data_pipeline_service.app import app
 monkeypatch.setattr('backend.data_pipeline_service.speed_router.approval_identity',lambda *a,**kw:'publisher')
 response=TestClient(app).post('/api/v1/pipeline/speed/reconciliations/'+linked['reconciliation_id']+'/publish',json={})
 assert response.status_code==409 and 'Change Control' in response.json()['detail']


def test_event_processing_requires_execution_credentials_not_read_access(linked,monkeypatch):
 from fastapi.testclient import TestClient
 from backend.data_pipeline_service.app import app
 from backend.depo_platform.authorization import approval_identity
 monkeypatch.setattr('backend.data_pipeline_service.speed_router.approval_identity',approval_identity)
 monkeypatch.setenv('AUTH_MODE','token');monkeypatch.setenv('DEPO_CREDENTIAL_STORE','environment')
 monkeypatch.setenv('GRAPH_READ_TOKEN','reader-key');monkeypatch.setenv('DATA_JOB_EXECUTION_TOKEN','executor-key');monkeypatch.setenv('DATA_JOB_EXECUTION_TOKEN_ACTOR','verified-executor')
 body={'job_id':'validate','version':'1.0.0','expected_digest':speed._digest(linked)}
 route='/api/v1/pipeline/speed/reconciliations/'+linked['reconciliation_id']+'/jobs'
 client=TestClient(app)
 assert client.post(route,json=body,headers={'Authorization':'Bearer reader-key'}).status_code==403
 assert not run_records.store.all()
 result=client.post(route,json=body,headers={'Authorization':'Bearer executor-key'})
 assert result.status_code==202 and result.json()['change_request']['requested_by']=='verified-executor'
 assert not run_records.store.all()

def test_stored_foreign_run_cannot_supply_event_lineage(linked):
 record=run_records.get(execute(linked)['receipt']['run_id']);review=speed.reconciliations.get(linked['reconciliation_id'])
 run_records.store.put(record['run_id'],{**record,'input_manifest':{**record['input_manifest'],'event_review_id':'foreign'}})
 with pytest.raises(HTTPException):jobs.lineage(review)


def test_event_scope_preview_is_read_only_and_identifies_workflow_drift(linked, monkeypatch):
    from fastapi.testclient import TestClient
    from backend.data_pipeline_service.app import app

    monkeypatch.setattr('backend.data_pipeline_service.speed_router.approval_identity',
                        lambda *args, **kwargs: 'execution-owner')
    review_id = linked['reconciliation_id']
    endpoint = f'/api/v1/pipeline/speed/reconciliations/{review_id}/jobs/preview'
    payload = {'job_id': 'validate', 'version': '1.0.0', 'expected_digest': speed._digest(linked)}
    client = TestClient(app)
    first = client.post(endpoint, json=payload)
    assert first.status_code == 200, first.text
    scope = first.json()
    assert scope['event_ids'] == ['event-one']
    assert scope['artifact_ids'] == [speed.events.get('event-one')['artifact_id']]
    assert not run_records.store.all()
    assert speed.reconciliations.get(review_id) == linked
    assert client.post(endpoint, json=payload).json() == scope

    definition = job_definitions.get('validate', '1.0.0')
    job_definitions.store.put('validate:1.0.0', {**definition, 'name': 'Updated definition'})
    changed = client.post(endpoint, json=payload)
    assert changed.status_code == 200
    assert changed.json()['scope_digest'] != scope['scope_digest']
    assert not run_records.store.all()
