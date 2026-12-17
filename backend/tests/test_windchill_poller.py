"""Windchill poller: configuration, the change number file, the poll cycle, and the refusal without an on-behalf-of token."""
import asyncio
import json
import logging
import re

import httpx
import pytest

from backend.windchill_mcp import poller

OID = 'OR:wt.change2.WTChangeRequest2:123456'
PART = 'OR:wt.part.WTPart:310605'
SECRET = 'apim-secret-value'
EVENT_TOKEN = 'event-token-value'
PERSON_TOKEN = 'person-obo-token'
FIXED_TIME = '2026-12-07T10:00:00Z'


async def _person_token():
    return PERSON_TOKEN


def _env(tmp_path, **overrides):
    numbers = tmp_path / 'changes.txt'
    numbers.write_text('CR-1\n', encoding='utf-8')
    env = {
        'WINDCHILL_MCP_ENABLED': 'true',
        'WINDCHILL_MCP_URL': 'https://example.test/mcp',
        'WINDCHILL_MCP_APIM_KEY': SECRET,
        'EIF_PLM_SOURCE_ID': 'src-123',
        'SPEED_EVENT_TOKEN': EVENT_TOKEN,
        'WINDCHILL_MCP_CHANGE_NUMBERS_FILE': str(numbers),
        'WINDCHILL_MCP_POLL_SECONDS': '120',
        'WINDCHILL_MCP_DISCOVER': 'false',
        'WINDCHILL_MCP_STATE_FILE': str(tmp_path / 'state.json'),
    }
    env.update(overrides)
    return {k: v for k, v in env.items() if v is not None}


def _settings(tmp_path, **overrides):
    return poller.Settings.from_env(_env(tmp_path, **overrides))


def _windchill(numbers_with_rows, calls, auth_seen=None):
    def handler(request):
        if auth_seen is not None:
            auth_seen.append(request.headers.get('authorization'))
        body = json.loads(request.content)
        if body.get('method') == 'initialize':
            return httpx.Response(200, json={'jsonrpc': '2.0', 'id': body['id'], 'result': {}}, headers={'mcp-session-id': 's'})
        if body.get('method') == 'notifications/initialized':
            return httpx.Response(202)
        number = re.search(r"Number eq '([^']+)'", body['params']['arguments']['filter']).group(1)
        calls.append(number)
        rows = numbers_with_rows.get(number, [])
        text = json.dumps({'value': rows})
        return httpx.Response(200, json={'jsonrpc': '2.0', 'id': body['id'],
                                         'result': {'isError': False, 'content': [{'type': 'text', 'text': text}]}})
    return httpx.MockTransport(handler)


def _eif(statuses, posted):
    def handler(request):
        body = json.loads(request.content)
        posted.append(body['change_id'])
        status = statuses.get(body['change_id'], 202)
        if status == 202:
            return httpx.Response(202, json={'tracking_id': 'plm-1'})
        return httpx.Response(status, json={'detail': 'x'})
    return httpx.MockTransport(handler)


def _row(number):
    return {'ID': OID, 'Number': number, 'Name': 'n', 'State': 'OPEN', 'Iteration': 'A.1', 'AffectedObjects': [{'ID': PART}]}


def test_disabled_integration_is_refused(tmp_path):
    with pytest.raises(poller.SettingsError, match='not true'):
        poller.Settings.from_env(_env(tmp_path, WINDCHILL_MCP_ENABLED='false'))


def test_missing_settings_are_named_but_their_values_are_not_echoed(tmp_path):
    with pytest.raises(poller.SettingsError) as info:
        poller.Settings.from_env(_env(tmp_path, SPEED_EVENT_TOKEN=None, EIF_PLM_SOURCE_ID=''))
    message = str(info.value)
    assert 'SPEED_EVENT_TOKEN' in message and 'EIF_PLM_SOURCE_ID' in message
    assert SECRET not in message and EVENT_TOKEN not in message


def test_interval_below_minimum_is_refused(tmp_path):
    with pytest.raises(poller.SettingsError, match='at least'):
        poller.Settings.from_env(_env(tmp_path, WINDCHILL_MCP_POLL_SECONDS='1'))


def test_static_bearer_token_setting_is_ignored(tmp_path):
    settings = _settings(tmp_path, WINDCHILL_MCP_BEARER_TOKEN='static-token')
    assert settings.mcp_headers(PERSON_TOKEN) == {'Ocp-Apim-Subscription-Key': SECRET, 'Authorization': f'Bearer {PERSON_TOKEN}'}
    assert 'static-token' not in repr(settings)


def test_change_number_file_skips_blanks_comments_invalid_and_duplicates(tmp_path):
    path = tmp_path / 'changes.txt'
    path.write_text('# list\n\nCR-1\nCR-1\n  CR-2  \nbad value\nCR-3 or 1\n', encoding='utf-8')
    assert poller.read_change_numbers(path) == ['CR-1', 'CR-2']


def test_cycle_sends_the_person_token_and_remembers_the_done_ones(tmp_path):
    settings = _settings(tmp_path)
    calls, posted, done, auth = [], [], set(), []
    results = asyncio.run(poller.poll_cycle(settings, done, token_provider=_person_token, occurred_at=lambda: FIXED_TIME,
                                            mcp_transport=_windchill({'CR-1': [_row('CR-1')]}, calls, auth),
                                            event_transport=_eif({}, posted)))
    assert [r.outcome for r in results] == ['accepted']
    assert done == {'CR-1'} and posted == ['CR-1']
    assert auth and all(value == f'Bearer {PERSON_TOKEN}' for value in auth)

    again = asyncio.run(poller.poll_cycle(settings, done, token_provider=_person_token,
                                          mcp_transport=_windchill({}, calls), event_transport=_eif({}, posted)))
    assert again == [] and calls == ['CR-1']


def test_failed_change_is_retried_on_the_next_cycle(tmp_path):
    settings = _settings(tmp_path)
    done, posted = set(), []
    rows = {'CR-1': [_row('CR-1')]}
    asyncio.run(poller.poll_cycle(settings, done, token_provider=_person_token,
                                  mcp_transport=_windchill(rows, []), event_transport=_eif({'CR-1': 500}, posted)))
    assert done == set()
    results = asyncio.run(poller.poll_cycle(settings, done, token_provider=_person_token,
                                            mcp_transport=_windchill(rows, []), event_transport=_eif({}, posted)))
    assert [r.outcome for r in results] == ['accepted'] and done == {'CR-1'}


def test_run_loops_with_the_interval_and_survives_a_missing_file(tmp_path, caplog):
    settings = _settings(tmp_path)
    settings.numbers_file.unlink()
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    with caplog.at_level(logging.ERROR, logger='eif.windchill_poller'):
        asyncio.run(poller.run(settings, token_provider=_person_token, cycles=3, sleep=fake_sleep))
    assert sleeps == [120, 120]
    assert sum('could not read' in record.message for record in caplog.records) == 3


def test_main_refuses_to_run_without_an_on_behalf_of_provider(tmp_path, monkeypatch, caplog):
    for name, value in _env(tmp_path).items():
        monkeypatch.setenv(name, value)
    # A developer's shell may export the service token; this test needs it absent.
    monkeypatch.delenv('WINDCHILL_MCP_SERVICE_TOKEN', raising=False)
    with caplog.at_level(logging.ERROR, logger='eif.windchill_poller'):
        assert poller.main(['--once']) == 2
    assert any('Nothing was sent' in record.message for record in caplog.records)


def test_apim_key_header_name_follows_customer_apim(tmp_path):
    settings = poller.Settings.from_env(_env(tmp_path, WINDCHILL_MCP_APIM_HEADER='api-key'))
    assert settings.mcp_headers('')['api-key'] == SECRET
    assert 'Ocp-Apim-Subscription-Key' not in settings.mcp_headers('')
    with pytest.raises(poller.SettingsError):
        poller.Settings.from_env(_env(tmp_path, WINDCHILL_MCP_APIM_HEADER='Authorization'))


def _approval_settings(**extra):
    return poller.Settings(mcp_url='https://wc.example/mcp', apim_key='', data_base='https://eif.example', source_id='s',
                           event_token='t', numbers_file=None, interval_seconds=120, approval_token='job-token', read_token='read', **extra)


def test_auto_approval_drives_the_event_change_to_execution():
    states = iter(['submitted', 'accepted', 'authorized', 'executing', 'executed'])
    sent = []

    def handler(request):
        assert request.headers['Authorization'] == ('Bearer read' if request.method == 'GET' else 'Bearer job-token')
        if request.method == 'GET':
            return httpx.Response(200, json={'current_plan_digest': 'd', 'change_request': {'state': next(states), 'revision': len(sent)}})
        sent.append(json.loads(request.content)['action'])
        return httpx.Response(200, json={})

    item = {'processing_change_id': 'pc-1'}

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            await poller.auto_approve(_approval_settings(auto_approve=True), http, '00009', item)
    asyncio.run(run())
    assert sent == ['accept', 'authorize', 'execute', 'reconcile']


def test_auto_approval_is_off_by_default_and_reports_a_refusal():
    calls = []

    def handler(request):
        calls.append(request.method)
        if request.method == 'GET':
            return httpx.Response(200, json={'current_plan_digest': 'd', 'change_request': {'state': 'submitted', 'revision': 1}})
        return httpx.Response(403, json={'detail': 'Enter your personal project approval key'})

    async def run(settings, item):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            await poller.auto_approve(settings, http, '00009', item)
    off, on = {'processing_change_id': 'pc-1'}, {'processing_change_id': 'pc-1'}
    asyncio.run(run(_approval_settings(), off))
    assert calls == []
    asyncio.run(run(_approval_settings(auto_approve=True), on))
    assert on['detail'] == 'Automatic accept refused (HTTP 403)'


def _stack(windchill='windchill_ap242_product_alignment_b'):
    return {'layers': [{'ontologies': [
        {'family': 'Decision ontology', 'ontology_id': 'ceim_decision_1_1_x', 'created_at': '2026-12-01', 'history': []},
        {'family': 'Windchill to AP242 product alignment', 'ontology_id': 'windchill_ap242_product_alignment_old',
         'created_at': '2026-12-10', 'history': [{'ontology_id': 'merged_1_x', 'created_at': '2026-12-16'},
                                                 {'ontology_id': windchill, 'created_at': '2026-12-15'}]}]}]}


def test_merge_sources_takes_newest_source_version_and_needs_every_family():
    from backend.windchill_mcp.poller import DEFAULT_MERGE_FAMILIES, merge_sources
    assert DEFAULT_MERGE_FAMILIES == ('Windchill to AP242 product alignment', 'Decision ontology')
    # The newer draft wins over the older current version; an earlier merge result is never a source.
    assert merge_sources(_stack(), DEFAULT_MERGE_FAMILIES) == ['windchill_ap242_product_alignment_b', 'ceim_decision_1_1_x']
    assert merge_sources({'layers': []}, DEFAULT_MERGE_FAMILIES) is None


def test_ontology_merge_previews_once_per_new_source_version():
    import asyncio, json as _json
    import httpx
    from backend.windchill_mcp import poller
    posts, stack = [], {'value': _stack()}

    def handler(request):
        if request.method == 'GET':
            return httpx.Response(200, json=stack['value'])
        posts.append(_json.loads(request.content))
        assert request.headers['Authorization'] == 'Bearer write-token'
        return httpx.Response(200, json={'preview_id': f'p{len(posts)}'})

    settings = _merge_settings()
    state, transport = {}, httpx.MockTransport(handler)
    assert asyncio.run(poller.ontology_merge(settings, state, transport)).startswith('preview p1')
    assert posts[0]['source_ontology_ids'] == ['windchill_ap242_product_alignment_b', 'ceim_decision_1_1_x']
    assert asyncio.run(poller.ontology_merge(settings, state, transport)) == 'up to date'
    stack['value'] = _stack(windchill='windchill_ap242_product_alignment_c')
    assert asyncio.run(poller.ontology_merge(settings, state, transport)).startswith('preview p2')
    assert len(posts) == 2 and state['ontology_merge']['preview_id'] == 'p2'


def _merge_settings(**extra):
    from backend.windchill_mcp import poller
    return poller.Settings(mcp_url='https://wc.eif-dt.example/mcp', apim_key='', data_base='http://127.0.0.1:8019',
                           source_id='s', event_token='t', numbers_file=None, interval_seconds=60,
                           merge_enabled=True, merge_families=poller.DEFAULT_MERGE_FAMILIES,
                           read_token='read-token', ontology_token='write-token', **extra)


def test_merge_families_setting_needs_two_names():
    import pytest
    from backend.windchill_mcp.poller import SettingsError, _merge_families
    assert _merge_families({'WINDCHILL_ONTOLOGY_MERGE_FAMILIES': 'A; B'}) == ('A', 'B')
    with pytest.raises(SettingsError):
        _merge_families({'WINDCHILL_ONTOLOGY_MERGE_FAMILIES': 'A'})
