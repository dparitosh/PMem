"""Auto-pull: discovery by LastModified checkpoint, then prepare and decision start, with persisted state."""
import asyncio
import json

import httpx
import pytest

from backend.windchill_mcp import contract, event_sync, poller


def _settings(tmp_path, **extra):
    env = {'WINDCHILL_MCP_ENABLED': 'true', 'WINDCHILL_MCP_URL': 'https://example.test/mcp',
           'EIF_PLM_SOURCE_ID': 'windchill-prod', 'SPEED_EVENT_TOKEN': 'event-t', 'GRAPH_READ_TOKEN': 'read-t',
           'WINDCHILL_MCP_STATE_FILE': str(tmp_path / 'state.json'), 'WINDCHILL_MCP_DISCOVER_SINCE': '2026-12-01T00:00:00Z'}
    env.update(extra)
    return poller.Settings.from_env(env)


def test_discovery_query_is_read_only_and_validated():
    tool, args = contract.changed_change_requests('2026-12-01T00:00:00Z')
    assert tool == 'wc_query' and args['filter'] == 'LastModified gt 2026-12-01T00:00:00Z'
    with pytest.raises(contract.ContractError):
        contract.changed_change_requests("2026-12-01' or 1 eq 1")


def test_settings_reject_bad_job_and_since(tmp_path):
    with pytest.raises(poller.SettingsError):
        _settings(tmp_path, EIF_PLM_PROCESSING_JOB='bad job')
    with pytest.raises(poller.SettingsError):
        _settings(tmp_path, WINDCHILL_MCP_DISCOVER_SINCE='yesterday')
    assert _settings(tmp_path).numbers_file is None


def test_discover_advances_checkpoint(tmp_path):
    settings = _settings(tmp_path)
    rows = [{'Number': '00008', 'LastModified': '2026-12-08T10:00:00Z'}, {'Number': 'bad number!', 'LastModified': 'x'}]

    def handler(request):
        body = json.loads(request.content)
        if body.get('method') == 'initialize':
            return httpx.Response(200, json={'jsonrpc': '2.0', 'id': 1, 'result': {}}, headers={'mcp-session-id': 's'})
        if body.get('method') != 'tools/call':
            return httpx.Response(202)
        assert body['params']['arguments']['filter'] == 'LastModified gt 2026-12-01T00:00:00Z'
        return httpx.Response(200, json={'jsonrpc': '2.0', 'id': body['id'],
                                         'result': {'content': [{'type': 'text', 'text': json.dumps({'value': rows})}]}})
    state = poller.load_state(settings.state_file)
    found = asyncio.run(poller.discover_changes(settings, state, {}, transport=httpx.MockTransport(handler)))
    assert found == ['00008'] and state['checkpoint'] == '2026-12-08T10:00:00Z'


def test_advance_prepares_then_starts_decision_after_approval(tmp_path):
    settings = _settings(tmp_path)
    tid = event_sync.tracking_id_for('windchill-prod', '00008-v1')
    state = {'checkpoint': '', 'changes': {'00008': {'stage': 'recorded', 'tracking_id': tid}}}
    approved = {'yes': False}

    def handler(request):
        if request.url.path.endswith('/prepare'):
            assert json.loads(request.content) == {'job_id': 'semantic-source-validation', 'version': '1.1.0'}
            assert request.headers['authorization'] == 'Bearer event-t'
            return httpx.Response(202, json={'tracking_id': tid, 'change_request_number': 'CR-9', 'processing_change_id': 'p1'})
        assert request.url.path == f'/api/v1/plm-events/{tid}/decision'
        assert request.headers['authorization'] == 'Bearer read-t'
        return httpx.Response(202, json={'run_id': 'goal-1'}) if approved['yes'] else httpx.Response(404, json={})

    transport = httpx.MockTransport(handler)
    asyncio.run(poller.advance(settings, state, transport=transport))
    assert state['changes']['00008']['stage'] == 'awaiting_approval'
    assert state['changes']['00008']['eif_change_request'] == 'CR-9'
    approved['yes'] = True
    asyncio.run(poller.advance(settings, state, transport=transport))
    assert state['changes']['00008'] == {**state['changes']['00008'], 'stage': 'decision_started', 'decision_run': 'goal-1'}
    poller.save_state(settings.state_file, state)
    assert poller.load_state(settings.state_file)['changes']['00008']['stage'] == 'decision_started'


def test_tracking_id_matches_the_data_pipeline():
    from backend.data_pipeline_service import speed_path
    assert event_sync.tracking_id_for('s', 'e') == 'plm-' + speed_path._digest(['s', 'e']).split(':', 1)[1]
