"""Poller health and the acceptance report: a Windchill outage is visible, not silent."""
import httpx
import pytest

from backend.windchill_mcp import acceptance, client, poller


def test_health_records_failure_start_and_clears_on_success():
    state = {}
    poller.record_health(state, 'WindchillMCPError: Windchill MCP returned HTTP 500.', at='2026-12-12T07:07:00+00:00')
    poller.record_health(state, 'WindchillMCPError: Windchill MCP returned HTTP 500.', at='2026-12-12T07:09:00+00:00')
    assert state['health']['failing_since'] == '2026-12-12T07:07:00+00:00'
    assert state['health']['failed_cycles'] == 2
    poller.record_health(state, None, at='2026-12-12T08:00:00+00:00')
    assert state['health'] == {'last_cycle_at': '2026-12-12T08:00:00+00:00', 'last_success_at': '2026-12-12T08:00:00+00:00',
                               'error': None, 'failing_since': None, 'failed_cycles': 0}


def test_mcp_error_carries_the_server_reason():
    response = httpx.Response(500, text='  Backend   Windchill\nunavailable  ')
    with pytest.raises(client.WindchillMCPError, match=r'HTTP 500: Backend Windchill unavailable'):
        client._parse(response, 1)
    with pytest.raises(client.WindchillMCPError, match=r'HTTP 502\.$'):
        client._parse(httpx.Response(502, text=''), 1)


def test_report_fails_only_on_fail_rows():
    report = acceptance.Report()
    report.add('llm', acceptance.WARN, 'unverified')
    assert not report.failed
    report.add('poller', acceptance.FAIL, 'stale')
    assert report.failed


def test_admin_agent_check_is_read_only_and_returns_counts(monkeypatch):
    import asyncio
    from backend.agentic_service import change_intelligence_routes as routes
    seen = {}

    async def fake_run(args):
        seen['run_agents'] = args.run_agents
        report = acceptance.Report()
        report.add('settings', acceptance.PASS, 'ok')
        report.add('windchill', acceptance.FAIL, 'HTTP 500')
        return report
    monkeypatch.setattr(acceptance, 'run', fake_run)
    body = asyncio.run(routes.agent_check(_identity=None))
    assert seen['run_agents'] is False
    assert body['counts'] == {'PASS': 1, 'WARN': 0, 'FAIL': 1} and body['failed'] is True
    assert [r['hop'] for r in body['rows']] == ['settings', 'windchill']


def test_state_keeps_health_and_submit_failures_across_restarts(tmp_path):
    path = tmp_path / 'state.json'
    state = poller.load_state(path)
    state['submit_failures'] = {'10015': {'detail': 'Change 10015 has no affected objects with a valid ID.', 'at': 't'}}
    poller.record_health(state, 'WindchillMCPError: HTTP 500', at='2026-12-12T07:07:00+00:00')
    poller.save_state(path, state)
    again = poller.load_state(path)
    assert again['submit_failures']['10015']['detail'].startswith('Change 10015')
    assert again['health']['failing_since'] == '2026-12-12T07:07:00+00:00'


def test_native_warning_does_not_gate_the_lessons_and_agent_steps(monkeypatch):
    import ast
    import inspect
    for mode, rows in (('native', 1), ('structured', 0)):
        monkeypatch.setenv('OLLAMA_PROPOSAL_MODE', mode)
        report = acceptance.Report()
        acceptance.check_proposal_mode(report)
        assert len(report.rows) == rows
    # The steps after the model check belong to run() itself, never to a condition on the proposal mode.
    tree = ast.parse(inspect.getsource(acceptance.run))
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.If) and 'OLLAMA_PROPOSAL_MODE' in ast.dump(n.test)]


def test_a_gateway_without_windchill_behind_it_is_named():
    import asyncio
    import httpx
    down = httpx.MockTransport(lambda request: httpx.Response(500, json={'statusCode': 500, 'message': 'Internal server error'}))
    with pytest.raises(client.WindchillMCPError, match='HTTP 500 when connecting.*stopped or unreachable.*Internal server error'):
        asyncio.run(client.call_tool('http://mcp.example', 'wc_query', {}, {}, transport=down))


def test_settings_drift_names_what_the_running_eif_uses_differently():
    file = {'USE_LLM': 'ollama', 'LLM_MODEL_NAME': 'llama3:latest', 'OLLAMA_DISCOVERY_ENABLED': 'false'}
    stale = {'status': 'route_missing', 'provider': 'ollama', 'model': 'llama3:latest',
             'endpoint': 'http://gateway.example/ollama/api/tags'}
    assert acceptance.settings_drift(stale, file) == ['model discovery is on, .env.local says OLLAMA_DISCOVERY_ENABLED=false']
    current = {'status': 'generation_unverified', 'provider': 'ollama', 'model': 'llama3:latest',
               'endpoint': 'http://gateway.example/ollama/api/chat', 'discovery_enabled': False}
    assert acceptance.settings_drift(current, file) == []
    assert acceptance.settings_drift({**current, 'model': 'llama3:8b'}, file) == [
        'model llama3:8b is running, .env.local says LLM_MODEL_NAME=llama3:latest']
    assert acceptance.settings_drift({**current, 'provider': 'openai'}, file) == [
        'provider openai is running, .env.local says USE_LLM=ollama']
    assert acceptance.settings_drift({}, file) == [] and acceptance.settings_drift({'provider': 'ollama'}, {}) == []
    # Without the setting the code default (discovery on) applies, so a running discovery is no difference.
    assert acceptance.settings_drift(stale, {'USE_LLM': 'ollama'}) == []
