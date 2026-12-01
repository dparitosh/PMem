"""Regression coverage for record, definition and execution identities (one publication record per ontology)."""
from backend.oslc_service.change_control import normalize, SUMMARY_FIELDS
from backend.agentic_service.page_tasks import summary, page_binding

def test_publication_record_is_keyed_by_ontology_and_keeps_job_evidence():
    first=normalize('publications',{'ontology_id':'motor','job_id':'publish-1','status':'queued'})
    assert first['record_key']=='publications:motor' and first['identifier']=='motor'
    assert first['evidence']['ontology_id']=='motor' and first['evidence']['job_id']=='publish-1'
    assert first['workspace']=='#/ontology?target=motor'

def test_pipeline_definition_and_execution_remain_separate():
    record=normalize('pipeline',{'run_id':'run-1','job_id':'validate','job_name':'Validate semantic source','job_version':'2','status':'completed'})
    assert record['title']=='Engineering data validation'
    assert record['identifier']=='run-1' and record['evidence']['job_id']=='validate'
    assert record['workspace']=='#/data-flow/run-1'
    assert 'job_name' in SUMMARY_FIELDS

def test_publication_normalization_does_not_rewrite_records():
    record={'ontology_id':'motor','artifact_sha256':'digest-1','status':'published'}
    assert normalize('publications',record)['record_key']=='publications:motor'
    assert record=={'ontology_id':'motor','artifact_sha256':'digest-1','status':'published'}

def test_page_task_keeps_definition_id_separate_from_run():
    row=summary({'run_id':'run-1','workflow_id':'definition-1','workflow_name':'Review mapping'},'workflow')
    assert row['title']=='definition-1' and row['run_id']=='run-1'
    assert page_binding('owner',{'page':'ontology'})['page_context']['page']=='ontology'
