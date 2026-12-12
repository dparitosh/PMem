"""Knowledge Companion: live CAPA, change and polling answers come from records, never from a model."""
import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest

from backend.agentic_service import windchill_status as ws
from backend.agentic_service.companion import KnowledgeCompanion


def _entry(kind, number, state, status='no_agent_for_state', eif=None, **more):
    return {'kind': kind, 'number': number, 'title': f'Title {number}', 'state': state, 'status': status, 'detail': f'Detail {number}',
            'eif_attributes': {'status': eif} if eif else {}, **more}


def _state(age=30, **health):
    last = (datetime.now(timezone.utc) - timedelta(seconds=age)).isoformat()
    rows = [_entry('CAPA', '0000010017', 'Plan', 'done', 'COMPLETED_IMPLEMENTATION', agent='solution', eif_attached=['a.pdf', 'b.pdf']),
            _entry('CAPA', '0000010012', 'Closure', 'done', 'FAILED'), _entry('CAPA', 'CAPA-IM-0001', 'Evaluation'),
            _entry('CR', '00009', 'Open')]
    return {'health': {'last_success_at': last, 'error': None, **health}, 'changes': {}, 'process': {f"{e['kind']}:{e['number']}": e for e in rows}}


ROW = {'Number': '0000010017', 'Name': 'Inner race', 'State': {'Value': 'IMPLEMENTATION', 'Display': 'Implementation'},
       'EIF_STATUS': {'Value': 'PENDING', 'Display': 'Pending'}, 'EIF_SOLU_OPTIONS': 'O1 rework | O2 redesign', 'Attachments': [{'FileName': 'a.pdf'}],
       'LastModified': '2026-12-12T14:35:59Z'}


@pytest.fixture
def windchill(tmp_path, monkeypatch):
    path = tmp_path / 's.json'
    path.write_text(json.dumps(_state()), encoding='utf-8')
    monkeypatch.setenv('WINDCHILL_MCP_ENABLED', 'true')
    monkeypatch.setenv('WINDCHILL_MCP_STATE_FILE', str(path))
    monkeypatch.delenv('WINDCHILL_MCP_POLL_SECONDS', raising=False)

    async def live(kind, number):
        return {**ROW, 'Number': number} if number == '0000010017' else None
    monkeypatch.setattr(ws, '_live', live)
    return path


def ask(question):
    return asyncio.run(KnowledgeCompanion().ask(question, headers={}))


@pytest.mark.parametrize('question,expected', [
    ('What is the status of CAPA 0000010017?', ('records', [('CAPA', '0000010017')])),
    ('0000010017 status', ('records', [('CAPA', '0000010017')])),
    ('root cause of CAPA 0000010017', ('records', [('CAPA', '0000010017')])),
    ('is CAPA-IM-0001 done', ('records', [('CAPA', 'CAPA-IM-0001')])),
    ('status of change 00009', ('records', [('CR', '00009')])),
    ('status of CAPA 0000099999', ('records', [('CAPA', '0000099999')])),
    ('Which CAPAs failed?', ('list', 'CAPA')),
    ('list CAPAs in Plan', ('list', 'CAPA')),
    ('is polling working', ('polling', None)),
    ('is Windchill connected', ('polling', None)),
    ('check the Windchill agents', ('check', None)),
    ('are the CAPA agents working', ('check', None)),
    ('run the agent check', ('check', None)),
])
def test_process_questions_are_recognised(question, expected):
    assert ws.intent(question, _state()) == expected


@pytest.mark.parametrize('question', [
    'What parts does change 00010 impact?', 'What requirements are associated with induction motor?', 'What AP242 to QIF mappings are available?',
    'What is a CAPA?', 'Which agents are available?', 'What is an agent?', 'What does the CAPA state mean, by definition?', 'mapping change status', 'Show changes for SHAFT-1500',
    'What is the current state of SHAFT-1500?', 'tell me about the motor 1500 part', 'status of ECO-1001', 'engineering changes that are done'])
def test_other_questions_are_left_to_the_graph(question):
    assert ws.intent(question, _state()) is None


def test_one_capa_is_read_live_and_differences_are_named(windchill):
    result = ask('What is the status of CAPA 0000010017?')
    text = result['response']
    assert result['answerable'] and result['generation']['status'] == 'not_requested'
    assert '| State in Windchill | Implementation |' in text and '| EIF status | Pending |' in text
    assert 'Read from Windchill at' in text and 'EIF last saw this record in state Plan' in text
    assert '| Missing attachments | b.pdf |' in text and 'O1 rework' in text
    assert all(f"[evidence:{e['resource_id']}]" in text for e in result['evidence'])


def test_long_results_are_whole_and_tables_end_before_the_citation(windchill, monkeypatch):
    long = 'O1 ' + 'rework the shaft seat ' * 20
    async def live(kind, number): return {**ROW, 'EIF_SOLU_OPTIONS': long}
    monkeypatch.setattr(ws, '_live', live)
    text = ask('status of CAPA 0000010017')['response']
    assert long.strip() in text and not any(line.startswith('|') and '[evidence:' in line for line in text.splitlines())


def test_parts_of_a_tracked_change_come_from_eif(windchill, monkeypatch):
    state = _state()
    state['changes'] = {'00009': {'stage': 'attached', 'parts': ['HOUS-1500', 'OP-020']}}
    windchill.write_text(json.dumps(state), encoding='utf-8')
    async def live(kind, number): return {'Number': number, 'State': {'Display': 'Open'}}
    monkeypatch.setattr(ws, '_live', live)
    assert '| Affected parts and documents | HOUS-1500, OP-020 |' in ask('What parts does change 00009 impact?')['response']


def test_windchill_down_falls_back_to_the_last_poll_and_says_so(windchill, monkeypatch):
    async def down(kind, number): raise TimeoutError
    monkeypatch.setattr(ws, '_live', down)
    result = ask('status of CAPA 0000010017')
    assert result['answerable'] and 'Windchill did not answer just now' in result['response'] and 'Completed implementation' in result['response']
    assert not ask('status of CAPA 0000099999')['answerable']


def test_unknown_record_is_not_replaced_by_another(windchill):
    result = ask('status of CAPA 0000099999')
    assert not result['answerable'] and result['evidence'] == [] and 'Windchill has no CAPA 0000099999' in result['response']


def test_lists_count_and_filter(windchill):
    failed = ask('Which CAPAs failed?')['response']
    assert failed.startswith('1 of 3 CAPA(s)') and '0000010012' in failed and '0000010017' not in failed
    plan = ask('How many CAPAs are in Plan state')['response']
    assert plan.startswith('1 of 3 CAPA(s) with state Plan') and '0000010017' in plan


def test_polling_working_stopped_and_failing(windchill):
    assert ask('is polling working')['response'].startswith('Polling is working.')
    windchill.write_text(json.dumps(_state(age=3600)), encoding='utf-8')
    assert 'looks stopped' in ask('is polling working')['response']
    windchill.write_text(json.dumps(_state(error='HTTP 503', failing_since='2026-12-12T10:00:00Z')), encoding='utf-8')
    assert 'is failing since' in ask('is polling working')['response']


def test_agent_check_is_the_admin_check_with_failures_first(windchill, monkeypatch):
    from backend.agentic_service import change_intelligence_routes as routes

    async def check():
        return {'rows': [{'outcome': 'PASS', 'hop': 'windchill', 'detail': 'CAPA read.'}, {'outcome': 'FAIL', 'hop': 'poller', 'detail': 'Stopped.'}],
                'counts': {'PASS': 1, 'WARN': 0, 'FAIL': 1}, 'failed': True, 'checked_at': '2026-12-12T14:00:00+00:00'}
    monkeypatch.setattr(routes, 'agent_check', check)
    text = ask('check the Windchill agents')['response']
    assert '1 passed, 0 warning(s), 1 failed' in text and text.index('| Failed | poller') < text.index('| Passed | windchill') and text.splitlines()[-1].startswith('No agent was run')

    async def broken(): raise TimeoutError
    monkeypatch.setattr(routes, 'agent_check', broken)
    result = ask('check the Windchill agents')
    assert not result['answerable'] and 'could not be completed' in result['response']


def test_off_when_windchill_is_not_enabled(monkeypatch):
    monkeypatch.setenv('WINDCHILL_MCP_ENABLED', 'false')
    assert asyncio.run(ws.answer('is polling working')) is None


@pytest.fixture
def agents_on(windchill, monkeypatch):
    monkeypatch.setenv('WINDCHILL_ORCHESTRATOR_ENABLED', 'true')

    async def live(kind, number):
        return {**ROW, 'Number': number, 'State': {'Value': 'PLAN', 'Display': 'Plan'}} if number == '0000010017' else (
            {**ROW, 'Number': number, 'State': {'Value': 'EVALUATION', 'Display': 'Evaluation'}} if number == 'CAPA-IM-0001' else None)
    monkeypatch.setattr(ws, '_live', live)
    return windchill


@pytest.mark.parametrize('question,process', [
    ('Process CAPA 0000010017', True), ('please re-run the agent for CAPA 0000010017', True), ('ask the poller to process change 00009', True),
    ('process status of CAPA 0000010017', False), ('Has CAPA 0000010017 been processed?', False), ('is CAPA 0000010017 running', False)])
def test_only_a_clear_instruction_is_a_processing_request(question, process):
    assert (ws.intent(question, _state())[0] == 'process') is process


def test_a_processing_request_only_shows_what_would_happen(agents_on):
    result = ask('Process CAPA 0000010017')
    assert result['retrieval']['action'] == {'type': 'process_windchill_record', 'kind': 'CAPA', 'number': '0000010017', 'agent': 'solution',
                                             'agent_label': 'Solution recommendation agent', 'state': 'Plan'}
    assert 'Nothing has started' in result['response'] and 'replaced in Windchill' in result['response']
    assert not agents_on.with_name('process-requests.jsonl').exists()


@pytest.mark.parametrize('question,reason', [
    ('Process CAPA-IM-0001', 'no EIF agent runs in that state'), ('Process CAPA 0000099999', 'Windchill has no CAPA'),
    ('Process CAPA 0000010017 and CAPA 0000010012', 'one record at a time')])
def test_requests_that_cannot_run_offer_no_confirmation(agents_on, question, reason):
    result = ask(question)
    assert reason in result['response'] and 'action' not in result['retrieval']


def _client(monkeypatch, actor='Reviewer'):
    from fastapi import FastAPI, HTTPException
    from fastapi.testclient import TestClient
    from backend.agentic_service import change_intelligence_routes as routes
    from backend.eif_platform import project_approval

    def review(request, profile, role):
        assert role == 'rca_reviewer'
        if request.headers.get('authorization') != 'Bearer approval':
            raise HTTPException(403, 'No approval access')
        return actor
    monkeypatch.setattr(project_approval, 'review_actor', review)
    app = FastAPI()
    app.include_router(routes.router)
    path = next(r.path for r in routes.router.routes if r.path.endswith('/process/requests/{kind}/{number}'))
    http = TestClient(app)
    return lambda number, token='approval', **body: http.post(path.format(kind='CAPA', number=number), headers={'Authorization': 'Bearer ' + token},
                                                              json={'agent': 'solution', 'state': 'Plan', 'reviewed': True, **body})


def test_the_route_needs_approval_and_the_confirmed_state_and_queues_once(agents_on, monkeypatch):
    post, queue = _client(monkeypatch), agents_on.with_name('process-requests.jsonl')
    assert post('0000010017', token='read').status_code == 403
    assert post('0000010017', reviewed=False).status_code == 422
    assert post('0000010017', state='Investigation', agent='rca').status_code == 409
    assert post('CAPA-IM-0001').status_code == 409
    assert not queue.exists()
    assert post('0000010017').json()['requested_by'] == 'Reviewer'
    assert post('0000010017').status_code == 409 and len(queue.read_text(encoding='utf-8').splitlines()) == 1
    assert 'Processing was requested by Reviewer' in ask('status of CAPA 0000010017')['response']
    assert 'already requested by Reviewer' in ask('process CAPA 0000010017')['response']
