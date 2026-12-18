"""Non-JSON or unusable responses must not stop the Windchill poller (audit finding 1, windchill-mcp-integration-2026-12-07)."""
import asyncio
import json
import logging
import re

import httpx
import pytest

from backend.windchill_mcp import client, event_sync, poller

OID = 'OR:wt.change2.WTChangeRequest2:123456'
PART = 'OR:wt.part.WTPart:310605'


def _row(number):
    return {'ID': OID, 'Number': number, 'Iteration': 'A.1', 'AffectedObjects': [{'ID': PART}]}


def _mcp(bad=frozenset(), html=False):
    """Windchill fake: numbers in `bad` get a non-JSON tools/call response; others get their row."""
    def handler(request):
        body = json.loads(request.content)
        if body.get('method') == 'initialize':
            return httpx.Response(200, json={'jsonrpc': '2.0', 'id': body['id'], 'result': {}}, headers={'mcp-session-id': 's'})
        if body.get('method') == 'notifications/initialized':
            return httpx.Response(202)
        number = re.search(r"Number eq '([^']+)'", body['params']['arguments']['filter']).group(1)
        if number in bad:
            return httpx.Response(200, content=b'<html>maintenance</html>', headers={'content-type': 'text/html'})
        text = json.dumps({'value': [_row(number)]})
        return httpx.Response(200, json={'jsonrpc': '2.0', 'id': body['id'],
                                         'result': {'isError': False, 'content': [{'type': 'text', 'text': text}]}})
    return httpx.MockTransport(handler)


def _eif(bad=frozenset()):
    """EIF fake: a 202 with a non-JSON body for numbers in `bad`."""
    def handler(request):
        body = json.loads(request.content)
        if body['change_id'] in bad:
            return httpx.Response(202, content=b'accepted, not json')
        return httpx.Response(202, json={'tracking_id': 'plm-1'})
    return httpx.MockTransport(handler)


def _submit(numbers, mcp, eif):
    return asyncio.run(event_sync.submit_changes(
        numbers, mcp_url='https://example.test/mcp', mcp_headers={}, data_base='http://eif.test', source_id='src',
        event_token='t', occurred_at='2026-12-07T10:00:00Z', mcp_transport=mcp, event_transport=eif))


def test_windchill_html_response_fails_that_change_and_the_rest_continue():
    results = _submit(['CR-1', 'CR-2'], _mcp(bad={'CR-1'}), _eif())
    assert [r.outcome for r in results] == ['failed', 'accepted']
    assert 'not JSON' in results[0].detail


def test_eif_non_json_acceptance_fails_that_change_and_the_rest_continue():
    results = _submit(['CR-1', 'CR-2'], _mcp(), _eif(bad={'CR-1'}))
    assert [r.outcome for r in results] == ['failed', 'accepted']
    assert results[0].detail == 'EIF returned a response that is not JSON'


def test_client_raises_a_library_error_for_a_non_json_body():
    def handler(request):
        return httpx.Response(200, content=b'<html>', headers={'content-type': 'text/html'})
    with pytest.raises(client.WindchillMCPError, match='not JSON'):
        asyncio.run(client.call_tool('https://example.test/mcp', 'wc_query', {}, {}, transport=httpx.MockTransport(handler)))


def _settings(tmp_path):
    numbers = tmp_path / 'changes.txt'
    numbers.write_text('CR-1\n', encoding='utf-8')
    return poller.Settings.from_env({
        'WINDCHILL_MCP_ENABLED': 'true', 'WINDCHILL_MCP_URL': 'https://example.test/mcp',
        'WINDCHILL_MCP_APIM_KEY': 'k', 'EIF_PLM_SOURCE_ID': 'src-123', 'SPEED_EVENT_TOKEN': 't',
        'WINDCHILL_MCP_CHANGE_NUMBERS_FILE': str(numbers), 'WINDCHILL_MCP_POLL_SECONDS': '120',
        'WINDCHILL_MCP_DISCOVER': 'false', 'WINDCHILL_MCP_STATE_FILE': str(tmp_path / 'state.json')})


def test_run_keeps_polling_after_a_number_file_with_invalid_bytes(tmp_path, caplog):
    settings = _settings(tmp_path)
    settings.numbers_file.write_bytes(b'\xff\xfe\x00 not text')
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    async def token():
        return 'person'

    with caplog.at_level(logging.ERROR, logger='eif.windchill_poller'):
        asyncio.run(poller.run(settings, token_provider=token, cycles=2, sleep=fake_sleep))
    assert len(sleeps) == 1
    assert sum('UnicodeDecodeError' in record.message for record in caplog.records) == 2


def test_run_keeps_polling_after_a_library_error_in_a_cycle(tmp_path, monkeypatch, caplog):
    settings = _settings(tmp_path)
    calls = []

    async def flaky_cycle(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise client.WindchillMCPError('Windchill MCP returned a response that is not JSON.')
        return []

    monkeypatch.setattr(poller, 'poll_cycle', flaky_cycle)

    async def token():
        return 'person'

    async def no_sleep(seconds):
        return None

    with caplog.at_level(logging.ERROR, logger='eif.windchill_poller'):
        asyncio.run(poller.run(settings, token_provider=token, cycles=2, sleep=no_sleep))
    assert len(calls) == 2
    assert any('WindchillMCPError' in record.message for record in caplog.records)


def test_eif_only_steps_run_when_a_windchill_step_fails(tmp_path, monkeypatch):
    """Audit N2 (agentic-orchestration-audit-2026-12-18): merge preview and instance linking need no Windchill."""
    from dataclasses import replace
    from backend.windchill_mcp import instance_link
    settings = replace(_settings(tmp_path), merge_enabled=True, instance_link_enabled=True)
    ran = []

    async def down(*args, **kwargs):
        raise client.WindchillMCPError('Windchill is down.')

    async def merge(settings, state):
        ran.append('merge')
        raise RuntimeError('merge broke')  # one EIF step failing does not stop the other

    async def link(state):
        ran.append('link')
        return {}

    monkeypatch.setattr(poller, 'poll_cycle', down)
    monkeypatch.setattr(poller, 'ontology_merge', merge)
    monkeypatch.setattr(instance_link, 'cycle', link)

    async def token():
        return 'person'

    async def no_sleep(seconds):
        return None

    asyncio.run(poller.run(settings, token_provider=token, cycles=1, sleep=no_sleep))
    assert ran == ['merge', 'link']
    state = poller.load_state(settings.state_file)
    assert state['health']['failed_cycles'] == 1 and 'Windchill is down' in state['health']['error']
