"""Windchill MCP contract: EIF's tool calls match the published tool names and payloads, and the client's protocol flow."""
import asyncio
import json

import httpx
import pytest

from backend.windchill_mcp import client, contract


def test_change_request_payload_matches_published_example():
    assert contract.change_request_with_affected_objects('00011') == ('wc_query', {
        'domain': 'ChangeMgmt', 'entity_set': 'ChangeRequests', 'filter': "Number eq '00011'", 'expand': 'AffectedObjects'})


def test_capa_payload_matches_published_example():
    assert contract.capa_with_affected_objects_and_sites('0000000001') == ('wc_query', {
        'domain': 'CAPA', 'entity_set': 'CAPAs', 'filter': "Number eq '0000000001'",
        'expand': 'AffectedObjects,PrimarySite,AdditionalSites,PrimaryRelatedPersonOrLocation'})


def test_bom_by_number_payload_matches_published_example():
    assert contract.bom_by_number('HS-101000') == ('wf_get_n_level_bom', {'view': 'Design', 'number': 'HS-101000', 'confirm': True})


def test_bom_by_oid_payload_matches_published_example():
    # The published example, with the part's version, state and view added to Part (checked live 2026-12-18).
    assert contract.bom_by_oid('OR:wt.part.WTPart:310605') == ('wc_invoke_action', {
        'domain': 'ProdMgmt',
        'path': "Parts('OR:wt.part.WTPart:310605')/PTC.ProdMgmt.GetPartStructure?$expand=Components($expand=Part($select=ID,Name,Number,Version,State,View,ObjectType),"
                "PartUse($select=ID,LineNumber,Quantity),Occurrence;$levels=max)",
        'confirm': True})


@pytest.mark.parametrize('bad', ["00011' or Number ne '", '', 'A B', 'x' * 65, "HS/1"])
def test_identifiers_that_could_change_the_query_are_refused(bad):
    with pytest.raises(contract.ContractError):
        contract.change_request_with_affected_objects(bad)
    with pytest.raises(contract.ContractError):
        contract.bom_by_number(bad)


@pytest.mark.parametrize('bad', ["Parts('x')", 'OR:wt.part.WTPart:abc', 'OR:wt.part.WTPart:1/../../x'])
def test_oid_must_be_a_windchill_oid(bad):
    with pytest.raises(contract.ContractError):
        contract.bom_by_oid(bad)


def _rpc(request: httpx.Request, seen: list) -> httpx.Response:
    body = json.loads(request.content)
    seen.append((body, dict(request.headers)))
    if body.get('method') == 'initialize':
        return httpx.Response(200, json={'jsonrpc': '2.0', 'id': body['id'], 'result': {'protocolVersion': '2025-06-18'}},
                              headers={'mcp-session-id': 'sess-1'})
    if body.get('method') == 'notifications/initialized':
        return httpx.Response(202)
    return httpx.Response(200, headers={'content-type': 'text/event-stream'},
                          text=f"event: message\ndata: {json.dumps({'jsonrpc': '2.0', 'id': body['id'], 'result': {'isError': False, 'content': [{'type': 'text', 'text': 'ok'}]}})}\n\n")


def test_client_runs_handshake_then_calls_the_tool_with_the_session():
    seen = []
    transport = httpx.MockTransport(lambda request: _rpc(request, seen))
    result = asyncio.run(client.call_tool('https://example.test/mcp', 'wc_query', {'domain': 'ChangeMgmt'},
                                          {'Ocp-Apim-Subscription-Key': 'k'}, transport=transport))
    assert result['content'][0]['text'] == 'ok'
    methods = [body.get('method') for body, _ in seen]
    assert methods == ['initialize', 'notifications/initialized', 'tools/call']
    call_body, call_headers = seen[2]
    assert call_body['params'] == {'name': 'wc_query', 'arguments': {'domain': 'ChangeMgmt'}}
    assert call_headers['mcp-session-id'] == 'sess-1' and call_headers['ocp-apim-subscription-key'] == 'k'


def test_json_error_from_the_server_is_raised_with_its_code():
    def handler(request):
        body = json.loads(request.content)
        if body.get('method') == 'initialize':
            return httpx.Response(200, json={'jsonrpc': '2.0', 'id': body['id'], 'result': {}})
        if body.get('method') == 'notifications/initialized':
            return httpx.Response(202)
        return httpx.Response(200, json={'jsonrpc': '2.0', 'id': body['id'], 'error': {'code': -32602, 'message': 'bad argument'}})
    with pytest.raises(client.WindchillMCPError, match='-32602'):
        asyncio.run(client.call_tool('https://example.test/mcp', 'wc_query', {}, {}, transport=httpx.MockTransport(handler)))


def test_unreachable_server_is_reported_without_the_url():
    def handler(request):
        raise httpx.ConnectError('refused', request=request)
    with pytest.raises(client.WindchillMCPError, match='not reachable') as info:
        asyncio.run(client.call_tool('https://example.test/mcp', 'wc_query', {}, {}, transport=httpx.MockTransport(handler)))
    assert 'example.test' not in str(info.value)
