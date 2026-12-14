"""Hardening from audit windchill-mcp-integration-2026-12-07: response size limit while reading, https for credentialed URLs,
and a guarded source listing in setup_source."""
import asyncio
import json

import httpx
import pytest

from backend.windchill_mcp import client, poller, setup_source


def _mcp_with_body(body: bytes):
    """Initialize and notify normally; the tools/call response carries `body`."""
    def handler(request):
        payload = json.loads(request.content)
        if payload.get('method') == 'initialize':
            return httpx.Response(200, json={'jsonrpc': '2.0', 'id': payload['id'], 'result': {}}, headers={'mcp-session-id': 's'})
        if payload.get('method') == 'notifications/initialized':
            return httpx.Response(202)
        return httpx.Response(200, content=body, headers={'content-type': 'application/json'})
    return httpx.MockTransport(handler)


def _call(transport, **kwargs):
    return asyncio.run(client.call_tool('https://example.test/mcp', 'wc_query', {}, {}, transport=transport, **kwargs))


def test_response_larger_than_the_limit_is_refused_while_reading():
    big = json.dumps({'jsonrpc': '2.0', 'id': 2, 'result': {'content': [{'type': 'text', 'text': 'x' * 5000}]}}).encode()
    with pytest.raises(client.WindchillMCPError, match='larger than the configured limit'):
        _call(_mcp_with_body(big), max_response_bytes=1000)


def test_response_within_the_limit_is_read_normally():
    small = json.dumps({'jsonrpc': '2.0', 'id': 2, 'result': {'content': [{'type': 'text', 'text': 'ok'}], 'isError': False}}).encode()
    result = _call(_mcp_with_body(small), max_response_bytes=10_000)
    assert result['content'][0]['text'] == 'ok'


def test_gzip_encoded_response_is_decoded_inside_the_limit():
    import gzip
    plain = json.dumps({'jsonrpc': '2.0', 'id': 2, 'result': {'content': [{'type': 'text', 'text': 'zipped'}], 'isError': False}}).encode()

    def handler(request):
        payload = json.loads(request.content)
        if payload.get('method') == 'initialize':
            return httpx.Response(200, json={'jsonrpc': '2.0', 'id': payload['id'], 'result': {}})
        if payload.get('method') == 'notifications/initialized':
            return httpx.Response(202)
        return httpx.Response(200, content=gzip.compress(plain), headers={'content-encoding': 'gzip', 'content-type': 'application/json'})
    assert _call(httpx.MockTransport(handler))['content'][0]['text'] == 'zipped'


def _env(**overrides):
    env = {
        'WINDCHILL_MCP_ENABLED': 'true', 'WINDCHILL_MCP_URL': 'https://azdtapimanager.azure-api.net/wc-mcp/mcp',
        'WINDCHILL_MCP_APIM_KEY': 'k', 'EIF_PLM_SOURCE_ID': 'src-123', 'SPEED_EVENT_TOKEN': 't',
        'WINDCHILL_MCP_CHANGE_NUMBERS_FILE': 'changes.txt', 'EIF_PLM_DATA_BASE': 'https://eif.example.test:8019',
    }
    env.update(overrides)
    return env


@pytest.mark.parametrize('name,value', [
    ('WINDCHILL_MCP_URL', 'http://azdtapimanager.azure-api.net/wc-mcp/mcp'),
    ('EIF_PLM_DATA_BASE', 'http://eif.example.test:8019'),
    ('EIF_PLM_DATA_BASE', 'ftp://eif.example.test'),
    ('WINDCHILL_MCP_URL', 'https:///mcp'),
])
def test_credentialed_urls_must_be_https_unless_loopback(name, value):
    with pytest.raises(poller.SettingsError, match='is refused because keys are sent'):
        poller.Settings.from_env(_env(**{name: value}))


@pytest.mark.parametrize('value', ['http://127.0.0.1:8019', 'http://localhost:8019', 'https://eif.example.test:8019'])
def test_loopback_http_and_any_https_are_accepted(value):
    assert poller.Settings.from_env(_env(EIF_PLM_DATA_BASE=value)).data_base == value


def test_setup_listing_that_is_not_json_is_reported_not_raised():
    def handler(request):
        if request.method == 'POST' and request.url.path.endswith('/approve'):
            return httpx.Response(200, json={'source_id': 'windchill-changes'})
        if request.method == 'POST':
            return httpx.Response(201, json={})
        return httpx.Response(200, content=b'<html>', headers={'content-type': 'text/html'})
    with pytest.raises(setup_source.SetupError, match='not the expected JSON'):
        setup_source.register_source(base='http://127.0.0.1:8019', token='t', read_token='r', source_id='windchill-changes',
                                     owner='o', transport=httpx.MockTransport(handler))
