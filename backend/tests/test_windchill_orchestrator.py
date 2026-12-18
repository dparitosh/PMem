"""State-driven agents: each CAPA and change starts the agent for its Windchill state, once per state and edit."""
import asyncio
import json

import httpx

from backend.windchill_mcp import orchestrator, poller

CAPAS = [{'Number': 'CAPA-IM-0001', 'Name': 'Micro slip', 'State': {'Value': 'INVESTIGATION', 'Display': 'Investigation'}, 'LastModified': '2026-12-08T15:45:16Z'},
         {'Number': 'CAPA-IM-0003', 'Name': 'Fix', 'State': {'Value': 'PLAN', 'Display': 'Plan'}, 'LastModified': '2026-12-09T00:00:00Z'},
         {'Number': 'CAPA-IM-0002', 'Name': 'Outer race', 'State': {'Value': 'INTAKE', 'Display': 'Intake'}, 'LastModified': '2026-12-10T03:56:41Z'}]
CHANGES = [{'Number': 'CR-IM-0002', 'Name': 'Housing', 'State': {'Value': 'AI_PENDING', 'Display': 'AI PENDING'}, 'LastModified': '2026-12-10T04:03:38Z'}]


def _settings(tmp_path):
    return poller.Settings.from_env({'WINDCHILL_MCP_ENABLED': 'true', 'WINDCHILL_MCP_URL': 'https://example.test/mcp',
                                     'EIF_PLM_SOURCE_ID': 'windchill-prod', 'SPEED_EVENT_TOKEN': 'e', 'GRAPH_READ_TOKEN': 'read-t',
                                     'WINDCHILL_MCP_STATE_FILE': str(tmp_path / 's.json'), 'WINDCHILL_ORCHESTRATOR_ENABLED': 'true'})


def _windchill(capas, changes):
    def handler(request):
        body = json.loads(request.content)
        if body.get('method') == 'initialize':
            return httpx.Response(200, json={'jsonrpc': '2.0', 'id': 1, 'result': {}}, headers={'mcp-session-id': 's'})
        if body.get('method') != 'tools/call':
            return httpx.Response(202)
        args = body['params']['arguments']
        assert body['params']['name'] == 'wc_query'  # read only
        rows = capas if args['entity_set'] == 'CAPAs' else changes
        return httpx.Response(200, json={'jsonrpc': '2.0', 'id': body['id'], 'result': {'content': [{'type': 'text', 'text': json.dumps({'value': rows})}]}})
    return httpx.MockTransport(handler)


def _agent(calls, accepted=True, status=200):
    def handler(request):
        calls.append(request.url.path)
        assert request.headers['authorization'] == 'Bearer read-t'
        return httpx.Response(status, json={'accepted': accepted, 'analysis': {'causes': [{}, {}]}, 'evidence': [{}] * 5})
    return httpx.MockTransport(handler)


def test_rules_follow_the_quality_process():
    assert orchestrator.rule_for('CAPA', 'INVESTIGATION').agent == 'rca'
    assert orchestrator.rule_for('CAPA', 'PLAN').agent == 'solution'
    assert orchestrator.rule_for('CAPA', 'IMPLEMENTATION') is None
    assert orchestrator.rule_for('CR', 'AI_PENDING').agent == 'impact'
    assert orchestrator.rule_for('CR', '', 'AI PENDING').agent == 'impact'  # display name alone also matches
    assert orchestrator.rule_for('CR', 'OPEN', 'Open') is None  # a plain Open CR no longer starts the impact agent
    assert orchestrator.rule_for('CR', 'RESOLVED').agent == 'change_summary'
    assert orchestrator.rule_for('CAPA', 'CLOSURE').agent == 'capa_summary'
    assert orchestrator.rule_for('CAPA', 'INTAKE') is None


def test_investigation_runs_rca_once_until_edited(tmp_path):
    settings, state, calls = _settings(tmp_path), {'changes': {}}, []
    wc = _windchill(CAPAS, CHANGES)

    def run():
        return asyncio.run(orchestrator.cycle(settings, state, {}, transport=wc, agent_transport=_agent(calls)))
    first = run()
    assert calls == ['/api/v1/change-intelligence/rca/CAPA/CAPA-IM-0001', '/api/v1/change-intelligence/solution/CAPA/CAPA-IM-0003']
    assert state['process']['CAPA:CAPA-IM-0001']['status'] == 'done'
    assert state['process']['CAPA:CAPA-IM-0003']['status'] == 'done'
    assert state['process']['CR:CR-IM-0002']['status'] == 'waiting'
    assert state['process']['CAPA:CAPA-IM-0002']['status'] == 'no_agent_for_state'
    assert first['done'] == 2
    run()
    assert len(calls) == 2  # same state, not edited: not run again
    CAPAS[0].update(LastModified='2026-12-11T00:00:00Z', EIF_STATUS={'Value': 'PENDING'})
    run()
    assert len(calls) == 2  # only EIF's own attributes and the time changed: not an edit
    CAPAS[0]['Name'] = 'Edited by quality'
    run()
    assert len(calls) == 3  # content edited in Windchill: run again
    CAPAS[0]['LastModified'] = '2026-12-08T15:45:16Z'
    CAPAS[0].pop('EIF_STATUS')
    CAPAS[0]['Name'] = 'Micro slip'


def test_failing_agent_is_tried_at_most_three_times_per_edit(tmp_path):
    settings, state, calls = _settings(tmp_path), {'changes': {}}, []
    wc = _windchill(CAPAS[:1], [])
    for _ in range(5):
        asyncio.run(orchestrator.cycle(settings, state, {}, transport=wc, agent_transport=_agent(calls, status=500)))
    assert len(calls) == 3 and state['process']['CAPA:CAPA-IM-0001']['status'] == 'failed'


def test_plan_without_rca_runs_the_rca_first(tmp_path):
    settings, state, seen = _settings(tmp_path), {'changes': {}}, []

    def handler(request):
        seen.append(request.url.path)
        if request.url.path.endswith('/solution/CAPA/CAPA-IM-0003') and seen.count(request.url.path) == 1:
            return httpx.Response(409, json={})
        return httpx.Response(200, json={'accepted': True, 'analysis': {'causes': [{}]}, 'evidence': [{}],
                                         'solution': {'options': [{}, {}], 'recommendation': {'options': ['O1']}}})
    asyncio.run(orchestrator.cycle(settings, state, {}, transport=_windchill(CAPAS[1:2], []), agent_transport=httpx.MockTransport(handler)))
    assert [p.rsplit('/', 3)[-3] for p in seen] == ['solution', 'rca', 'solution']
    assert 'recommended O1' in state['process']['CAPA:CAPA-IM-0003']['detail']


def test_open_change_reports_its_event_stage(tmp_path):
    settings = _settings(tmp_path)
    state = {'changes': {'CR-IM-0002': {'stage': 'outcome_written'}}}
    asyncio.run(orchestrator.cycle(settings, state, {}, transport=_windchill([], CHANGES), agent_transport=_agent([])))
    assert state['process']['CR:CR-IM-0002']['status'] == 'done'


def test_setting_and_state_survive_restart(tmp_path):
    settings = _settings(tmp_path)
    assert settings.orchestrator_enabled is True
    poller.save_state(settings.state_file, {'checkpoint': '', 'changes': {}, 'process': {'CAPA:X': {'status': 'done'}}})
    assert poller.load_state(settings.state_file)['process'] == {'CAPA:X': {'status': 'done'}}


def test_record_waiting_for_an_agent_runs_once_it_is_built(tmp_path):
    settings, calls = _settings(tmp_path), []
    state = {'changes': {}, 'process': {'CAPA:CAPA-IM-0003': {'agent': 'solution', 'status': 'not_available', 'modified': CAPAS[1]['LastModified']}}}
    asyncio.run(orchestrator.cycle(settings, state, {}, transport=_windchill(CAPAS[1:2], []), agent_transport=_agent(calls)))
    assert calls == ['/api/v1/change-intelligence/solution/CAPA/CAPA-IM-0003']


def test_resolved_change_and_closed_capa_start_the_learning_agent(tmp_path):
    settings, state, calls = _settings(tmp_path), {'changes': {}}, []
    capa = [{**CAPAS[0], 'Number': 'CAPA-IM-0009', 'State': {'Value': 'CLOSURE', 'Display': 'Closure'}}]
    cr = [{**CHANGES[0], 'State': {'Value': 'RESOLVED', 'Display': 'Resolved'}}]
    asyncio.run(orchestrator.cycle(settings, state, {}, transport=_windchill(capa, cr), agent_transport=_agent(calls)))
    assert sorted(calls) == ['/api/v1/change-intelligence/summary/CAPA/CAPA-IM-0009', '/api/v1/change-intelligence/summary/CR/CR-IM-0002']


def test_open_change_not_yet_recorded_is_queued_for_the_poller(tmp_path):
    settings, state = _settings(tmp_path), {'changes': {}}
    asyncio.run(orchestrator.cycle(settings, state, {}, transport=_windchill([], CHANGES), agent_transport=_agent([])))
    assert poller.take_reread_requests(settings) == ['CR-IM-0002']
    assert state['process']['CR:CR-IM-0002']['status'] == 'waiting'


def test_new_fingerprint_definition_is_adopted_without_rerunning_agents(tmp_path):
    settings, state, calls = _settings(tmp_path), {'changes': {}}, []
    wc = _windchill(CAPAS[:1], [])
    asyncio.run(orchestrator.cycle(settings, state, {}, transport=wc, agent_transport=_agent(calls)))
    entry = state['process']['CAPA:CAPA-IM-0001']
    row = {**CAPAS[0], 'AiSummary': 'by Windchill'}  # differs only in a field the new definition ignores
    wc = _windchill([row], [])
    entry['modified'] = orchestrator.content_fingerprint(row, orchestrator.PREVIOUS_NOT_CONTENT[0])
    entry.pop('fingerprint_version', None)  # stored under the older definition, content not edited
    asyncio.run(orchestrator.cycle(settings, state, {}, transport=wc, agent_transport=_agent(calls)))
    assert len(calls) == 1 and entry['fingerprint_version'] == orchestrator.FINGERPRINT_VERSION
    entry['modified'] = 'b' * 64  # older-definition fingerprint of content that was edited while the poller was off
    entry.pop('fingerprint_version')
    asyncio.run(orchestrator.cycle(settings, state, {}, transport=wc, agent_transport=_agent(calls)))
    assert len(calls) == 2
    wc = _windchill(CAPAS[:1], [])
    CAPAS[0]['Name'] = 'Edited by quality'
    asyncio.run(orchestrator.cycle(settings, state, {}, transport=wc, agent_transport=_agent(calls)))
    assert len(calls) == 3  # a real edit after the adoption still runs the agent
    CAPAS[0]['Name'] = 'Micro slip'


def test_windchill_unreachable_waits_without_using_an_attempt(tmp_path):
    settings, state, calls = _settings(tmp_path), {'changes': {}}, []
    wc = _windchill(CAPAS[:1], [])
    for _ in range(4):
        asyncio.run(orchestrator.cycle(settings, state, {}, transport=wc, agent_transport=_agent(calls, status=503)))
    entry = state['process']['CAPA:CAPA-IM-0001']
    assert len(calls) == 4 and entry['status'] == 'waiting' and entry['attempts'] == 0
    assert 'not reachable' in entry['detail']


def test_change_that_cannot_be_submitted_fails_with_reason_until_edited(tmp_path):
    import asyncio
    from types import SimpleNamespace
    from backend.windchill_mcp import poller
    state = {'changes': {}}
    poller.note_submit_results(state, [SimpleNamespace(change_number='10015', outcome='failed', tracking_id=None,
                                                       detail='Change 10015 has no affected objects with a valid ID.')])
    status, detail = asyncio.run(orchestrator.run_impact('10015', SimpleNamespace(), state))
    assert status == 'failed' and 'no affected objects' in detail   # reported, not re-queued forever
    poller.note_submit_results(state, [SimpleNamespace(change_number='10015', outcome='accepted', tracking_id='t', detail='')])
    assert '10015' not in state['submit_failures']


def test_agent_states_come_from_settings_with_the_defaults_unchanged():
    from backend.windchill_mcp import orchestrator as o
    assert [r.states for r in o.configured_rules({})] == [r.states for r in o.DEFAULT_RULES]
    rules = o.configured_rules({'WINDCHILL_STATES_IMPACT': 'Ready for EIF, AI-PENDING', 'WINDCHILL_STATES_RCA': 'Analysis'})
    impact = next(r for r in rules if r.agent == 'impact')
    assert impact.states == ('READY_FOR_EIF', 'AI_PENDING')
    assert next(r for r in rules if r.agent == 'rca').states == ('ANALYSIS',)


def test_a_bad_state_setting_is_refused_not_ignored():
    import pytest
    from backend.windchill_mcp import orchestrator as o
    with pytest.raises(ValueError, match='WINDCHILL_STATES_IMPACT'):
        o.configured_rules({'WINDCHILL_STATES_IMPACT': ' , ; '})
    with pytest.raises(ValueError, match='WINDCHILL_AGENT_MAX_ATTEMPTS'):
        o._attempts({'WINDCHILL_AGENT_MAX_ATTEMPTS': '0'})
    assert o._attempts({'WINDCHILL_AGENT_MAX_ATTEMPTS': '5'}) == 5


def test_impact_completed_status_is_configurable():
    from backend.windchill_mcp import attribute_sync as a
    done = a.impact_attributes('9', {'stage': 'attached'}, {'eif': {}, 'decision': {}}, 'IMPACT_DONE')
    assert done['EIF_STATUS'] == 'IMPACT_DONE'


def test_status_set_back_to_pending_runs_the_agent_once(tmp_path):
    settings, state, calls = _settings(tmp_path), {'changes': {}}, []
    row = {**CAPAS[1], 'EIF_STATUS': {'Value': 'COMPLETED_IMPLEMENTATION'}}

    def run(status=200):
        asyncio.run(orchestrator.cycle(settings, state, {}, transport=_windchill([row], []), agent_transport=_agent(calls, status=status)))
        return len(calls)
    assert run() == 1
    entry = state['process']['CAPA:CAPA-IM-0003']
    written = {'digest': 'd1', 'status': 'COMPLETED_IMPLEMENTATION', 'written_at': 't'}
    entry.update(eif_attributes=dict(written), eif_attached=['EIF-SOL-1.pdf'])
    assert run() == 1                                     # final status, nothing to do
    row['EIF_STATUS'] = {'Value': 'PENDING', 'Display': 'Pending'}
    entry['eif_progress'] = {'digest': 'd1'}
    assert run() == 1                                     # EIF's own PENDING while it writes is not a reset
    entry.pop('eif_progress')
    assert run() == 2                                     # a person reset it
    assert entry['eif_attributes']['digest'] is None and 'eif_attached' not in entry   # both are written again
    assert run() == 2                                     # one reset, one run
    entry.pop('eif_reset'), entry.update(eif_attributes=dict(written))   # EIF wrote the new result
    assert run() == 3                                     # a second reset runs again
    other = {'agent': 'impact', 'eif_attributes': written}
    assert not orchestrator.reset_to_pending(other, row) and not orchestrator.reset_to_pending({'agent': 'rca'}, row)


def test_a_confirmed_request_runs_the_agent_once_and_is_not_lost(tmp_path):
    from backend.windchill_mcp import process_requests as pr
    settings, state, calls = _settings(tmp_path), {'changes': {}}, []
    row = dict(CAPAS[1])

    def run():
        asyncio.run(orchestrator.cycle(settings, state, {}, transport=_windchill([row], []), agent_transport=_agent(calls)))
        return len(calls)
    assert run() == 1 and run() == 1
    entry = state['process']['CAPA:CAPA-IM-0003']
    entry.update(eif_attributes={'digest': 'd', 'status': 'COMPLETED_IMPLEMENTATION'}, eif_attribute_failures={'count': 3}, eif_attached=['a.pdf'])
    pr.submit(settings.state_file, 'CAPA', 'CAPA-IM-0003', 'solution', 'Reviewer')
    assert pr.pending(settings.state_file, state, 'CAPA', 'CAPA-IM-0003')['by'] == 'Reviewer'
    taken = pr.take(settings.state_file, {})       # stopped before its state was saved: the request is read again
    assert taken.exists() and pr.take(settings.state_file, state) == taken
    taken.unlink()
    assert run() == 2 and run() == 2
    assert entry['request']['by'] == 'Reviewer' and entry['eif_attributes']['digest'] is None and 'eif_attribute_failures' not in entry
    assert pr.pending(settings.state_file, state, 'CAPA', 'CAPA-IM-0003') is None


def test_a_request_is_dropped_when_the_record_moved_or_is_gone(tmp_path):
    from backend.windchill_mcp import process_requests as pr
    settings, calls = _settings(tmp_path), []
    state = {'changes': {}}
    for number in ('CAPA-IM-0002', 'CAPA-IM-0009'):
        pr.submit(settings.state_file, 'CAPA', number, 'solution', 'Reviewer')
    with pr.queue_file(settings.state_file).open('a') as handle:
        handle.write('not json\n{"kind": "CAPA", "number": "x; drop", "agent": "solution", "by": "a", "at": "b"}\n')
    pr.take(settings.state_file, state)
    assert len(state['process_requests']) == 2
    asyncio.run(orchestrator.cycle(settings, state, {}, transport=_windchill([CAPAS[2]], []), agent_transport=_agent(calls)))
    assert calls == [] and state['process_requests'] == {}
    assert 'Intake' in state['process']['CAPA:CAPA-IM-0002']['request']['refused']


def test_a_record_that_gave_up_runs_once_more_after_its_agent_is_updated(tmp_path, monkeypatch):
    settings, state, calls = _settings(tmp_path), {'changes': {}}, []
    wc = _windchill(CAPAS[:1], [])

    def run():
        asyncio.run(orchestrator.cycle(settings, state, {}, transport=wc, agent_transport=_agent(calls, status=500)))
    for _ in range(orchestrator.MAX_ATTEMPTS + 2):
        run()
    entry = state['process']['CAPA:CAPA-IM-0001']
    assert len(calls) == orchestrator.MAX_ATTEMPTS and entry['status'] == 'failed'   # gave up, waits for an edit
    assert entry['agent_version'] == orchestrator.AGENT_VERSIONS['rca']
    monkeypatch.setitem(orchestrator.AGENT_VERSIONS, 'rca', entry['agent_version'] + 1)
    run()
    assert len(calls) == orchestrator.MAX_ATTEMPTS + 1 and entry['attempts'] == 1   # one fresh round under the new version
    for _ in range(orchestrator.MAX_ATTEMPTS + 2):
        run()
    assert len(calls) == 2 * orchestrator.MAX_ATTEMPTS   # and it gives up again after that round


def test_an_update_does_not_rerun_finished_or_older_records_without_a_version(tmp_path):
    entry = {'status': 'done', 'attempts': 0}
    assert not orchestrator.retry_after_update(entry, 'capa_summary')
    stuck = {'status': 'failed', 'attempts': orchestrator.MAX_ATTEMPTS}   # stored before versions existed: version 1
    assert orchestrator.retry_after_update(stuck, 'capa_summary') and stuck['attempts'] == 0
    assert not orchestrator.retry_after_update({'status': 'failed', 'attempts': orchestrator.MAX_ATTEMPTS}, 'rca')


def test_a_model_outage_waits_without_using_an_attempt(tmp_path):
    settings, state, calls = _settings(tmp_path), {'changes': {}}, []
    wc = _windchill(CAPAS[:1], [])

    def down(request):
        calls.append(request.url.path)
        return httpx.Response(200, json={'accepted': False, 'model_unavailable': True, 'error': 'The language model is unavailable (HTTPStatusError).'})
    for _ in range(orchestrator.MAX_ATTEMPTS + 1):
        asyncio.run(orchestrator.cycle(settings, state, {}, transport=wc, agent_transport=httpx.MockTransport(down)))
    entry = state['process']['CAPA:CAPA-IM-0001']
    assert len(calls) == orchestrator.MAX_ATTEMPTS + 1   # tried every cycle, never given up
    assert entry['status'] == 'waiting' and entry['attempts'] == 0 and 'language model' in entry['detail']


def test_agents_stop_starting_when_the_cycle_time_is_used_and_resume_next_cycle(tmp_path, monkeypatch):
    settings, state, calls = _settings(tmp_path), {'changes': {}}, []
    wc = _windchill(CAPAS[:2], [])
    monkeypatch.setenv('WINDCHILL_AGENT_CYCLE_SECONDS', '1')
    clock = iter(range(0, 10000, 5))   # every reading of the time is 5 s later

    class Clock(orchestrator.datetime):
        @classmethod
        def now(cls, tz=None):
            return orchestrator.datetime.fromtimestamp(next(clock), tz)
    monkeypatch.setattr(orchestrator, 'datetime', Clock)
    first = asyncio.run(orchestrator.cycle(settings, state, {}, transport=wc, agent_transport=_agent(calls)))
    assert len(calls) == 1 and first.get('next_cycle') == 1      # the run that started finished; the other waits
    asyncio.run(orchestrator.cycle(settings, state, {}, transport=wc, agent_transport=_agent(calls)))
    assert len(calls) == 2 and {e['status'] for e in state['process'].values() if e.get('agent')} == {'done'}


def test_cycle_time_setting():
    assert orchestrator.cycle_seconds({}) == 900 and orchestrator.cycle_seconds({'WINDCHILL_AGENT_CYCLE_SECONDS': '0'}) == 0
    import pytest
    with pytest.raises(ValueError, match='WINDCHILL_AGENT_CYCLE_SECONDS'):
        orchestrator.cycle_seconds({'WINDCHILL_AGENT_CYCLE_SECONDS': '-5'})


def test_a_stopped_agent_service_waits_without_using_an_attempt(tmp_path):
    settings, state = _settings(tmp_path), {'changes': {}}
    wc = _windchill(CAPAS[:1], [])

    def refused(request):
        raise httpx.ConnectError('All connection attempts failed', request=request)
    for _ in range(orchestrator.MAX_ATTEMPTS + 1):
        asyncio.run(orchestrator.cycle(settings, state, {}, transport=wc, agent_transport=httpx.MockTransport(refused)))
    entry = state['process']['CAPA:CAPA-IM-0001']
    assert entry['status'] == 'waiting' and entry['attempts'] == 0 and 'not reachable' in entry['detail']


def test_progress_is_saved_after_each_agent_run(tmp_path):
    settings, state, calls = _settings(tmp_path), {'changes': {}}, []
    asyncio.run(orchestrator.cycle(settings, state, {}, transport=_windchill(CAPAS[:1], []), agent_transport=_agent(calls)))
    saved = json.loads(settings.state_file.read_text(encoding='utf-8'))
    assert saved['process']['CAPA:CAPA-IM-0001']['status'] == 'done'
