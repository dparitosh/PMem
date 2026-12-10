"""Windchill change -> EIF PLM event: mapping rules and the submit loop, with fake Windchill MCP and fake EIF transports."""
import asyncio
import json
import re

import httpx
import pytest

from backend.windchill_mcp import event_sync

OID = 'OR:wt.change2.WTChangeRequest2:123456'
PART_OID = 'OR:wt.part.WTPart:310605'
DATA_BASE = 'https://eif.example.test:8019'
SOURCE = 'src-123'
TOKEN = 'token-not-logged'
OCCURRED = '2026-12-07T09:30:00Z'


def _row(number='CR-0042', **overrides):
    row = {'ID': OID, 'Number': number, 'Name': 'Replace bearing seat', 'State': 'UNDER_REVIEW', 'Iteration': 'A.2',
           'AffectedObjects': [{'ID': PART_OID}]}
    row.update(overrides)
    return row


def _mcp_transport(rows_by_number, *, is_error=False):
    def handler(request):
        body = json.loads(request.content)
        if body.get('method') == 'initialize':
            return httpx.Response(200, json={'jsonrpc': '2.0', 'id': body['id'], 'result': {}}, headers={'mcp-session-id': 's'})
        if body.get('method') == 'notifications/initialized':
            return httpx.Response(202)
        number = re.search(r"Number eq '([^']+)'", body['params']['arguments']['filter']).group(1)
        payload = {'value': rows_by_number.get(number, [])}
        result = {'content': [{'type': 'text', 'text': json.dumps(payload)}], 'isError': is_error}
        return httpx.Response(200, json={'jsonrpc': '2.0', 'id': body['id'], 'result': result})
    return httpx.MockTransport(handler)


def _eif_transport(status_by_number, seen):
    def handler(request):
        body = json.loads(request.content)
        seen.append((str(request.url), dict(request.headers), body))
        status = status_by_number.get(body['change_id'], 202)
        if status == 202:
            return httpx.Response(202, json={'tracking_id': 'plm-abc', 'source_id': SOURCE, 'status': 'ready',
                                             'reconciliation_id': None, 'decision_path': '/api/v1/plm-events/plm-abc/decision'})
        return httpx.Response(status, json={'detail': 'x'})
    return httpx.MockTransport(handler)


def _submit(numbers, rows, eif_status=None, seen=None, is_error=False):
    return asyncio.run(event_sync.submit_changes(
        numbers, mcp_url='https://example.test/mcp', mcp_headers={'Ocp-Apim-Subscription-Key': 'k'},
        data_base=DATA_BASE, source_id=SOURCE, event_token=TOKEN, occurred_at=OCCURRED,
        mcp_transport=_mcp_transport(rows, is_error=is_error),
        event_transport=_eif_transport(eif_status or {}, seen if seen is not None else [])))


def test_mapping_produces_the_event_body_eif_accepts():
    body = event_sync.change_to_event(_row(), occurred_at=OCCURRED)
    assert body == {
        'event_id': 'CR-0042-A.2',
        'standard': 'Windchill',
        'occurred_at': OCCURRED,
        'object_id': OID,
        'revision': 'A.2',
        'decision_question': event_sync.DEFAULT_QUESTION,
        'records': {'change_number': 'CR-0042', 'name': 'Replace bearing seat', 'state': 'UNDER_REVIEW',
                    'affected_object_ids': [PART_OID],
                    'entities': [{'source_type': 'ChangeRequest', 'source_id': 'CR-0042',
                                  'attributes': {'name': 'Replace bearing seat', 'state': 'UNDER_REVIEW'}}]},
        'change_id': 'CR-0042',
        'issue_id': 'CR-0042',
    }


@pytest.mark.parametrize('override', [
    {'Number': ''}, {'Number': "CR' or 1 eq 1"}, {'ID': 'WTChangeRequest2:1'}, {'Iteration': ''}, {'Iteration': 'A 2'},
    {'AffectedObjects': []}, {'AffectedObjects': [{'ID': 'not-an-oid'}]}, {'AffectedObjects': 'x'},
])
def test_rows_missing_a_required_field_are_refused(override):
    with pytest.raises(event_sync.MappingError):
        event_sync.change_to_event(_row(**override), occurred_at=OCCURRED)


def test_tool_error_from_windchill_is_not_treated_as_data():
    with pytest.raises(event_sync.MappingError, match='tool error'):
        event_sync.rows_from_result({'isError': True, 'content': [{'type': 'text', 'text': '{"value": []}'}]})


def test_accepted_change_is_posted_with_the_source_and_token():
    seen = []
    results = _submit(['CR-0042'], {'CR-0042': [_row()]}, seen=seen)
    assert results == [event_sync.SubmitResult('CR-0042', 'accepted', tracking_id='plm-abc')]
    url, headers, body = seen[0]
    assert url == f'{DATA_BASE}/api/v1/pipeline/speed/plm/sources/{SOURCE}/events'
    assert headers['authorization'] == f'Bearer {TOKEN}'
    assert body['change_id'] == 'CR-0042' and body['object_id'] == OID


def test_unknown_change_is_reported_not_posted():
    seen = []
    results = _submit(['CR-9999'], {}, seen=seen)
    assert results[0].outcome == 'not_found' and seen == []


def test_outcomes_from_eif_are_reported_per_change():
    numbers = ['CR-1', 'CR-2', 'CR-3', 'CR-4']
    rows = {n: [_row(n, ID=OID)] for n in numbers}
    status = {'CR-2': 409, 'CR-3': 422, 'CR-4': 500}
    outcomes = [r.outcome for r in _submit(numbers, rows, eif_status=status)]
    assert outcomes == ['accepted', 'conflict', 'rejected', 'failed']


def test_one_bad_change_does_not_stop_the_others():
    rows = {'CR-1': [_row('CR-1', Iteration='bad iteration')], 'CR-2': [_row('CR-2')]}
    results = _submit(['CR-1', 'CR-2'], rows)
    assert [r.outcome for r in results] == ['failed', 'accepted']


def test_windchill_error_is_reported_and_token_is_not_in_any_result():
    results = _submit(['CR-1'], {'CR-1': [_row('CR-1')]}, is_error=True)
    assert results[0].outcome == 'failed'
    assert TOKEN not in repr(results)


def test_change_request_without_revision_uses_its_version_id():
    # Windchill change requests that are not revision-controlled return Revision '' and Version null.
    row = _row('00008', Iteration=None, Revision='', Version=None, VersionID='VR:wt.change2.WTChangeRequest2:340726')
    body = event_sync.change_to_event(row, occurred_at=OCCURRED)
    assert body['event_id'] == '00008-v340726'
    assert body['revision'] == 'v340726'


def test_read_all_follows_windchill_paging():
    import asyncio
    import json as _json
    import httpx as _httpx
    from backend.windchill_mcp import event_sync as es
    data = [{'Number': f'P-{i}'} for i in range(60)]
    seen = []

    def handler(request):
        body = _json.loads(request.content)
        if body.get('method') == 'initialize':
            return _httpx.Response(200, json={'jsonrpc': '2.0', 'id': 1, 'result': {}}, headers={'mcp-session-id': 's'})
        if body.get('method') != 'tools/call':
            return _httpx.Response(202)
        args = body['params']['arguments']; seen.append(args)
        skip = args.get('skip', 0); page = data[skip:skip + min(25, args['top'])]
        payload = {'value': page, **({'@odata.nextLink': 'x'} if skip + len(page) < len(data) else {})}
        return _httpx.Response(200, json={'jsonrpc': '2.0', 'id': body['id'], 'result': {'content': [{'type': 'text', 'text': _json.dumps(payload)}]}})
    t = _httpx.MockTransport(handler)
    rows = asyncio.run(es.read_all('https://example.test/mcp', 'wc_query', {'domain': 'ProdMgmt', 'entity_set': 'Parts', 'top': 1000}, {}, t))
    assert [r['Number'] for r in rows] == [d['Number'] for d in data] and [a.get('skip', 0) for a in seen] == [0, 25, 50]
    few = asyncio.run(es.read_all('https://example.test/mcp', 'wc_query', {'domain': 'ProdMgmt', 'entity_set': 'Parts', 'top': 30}, {}, t))
    assert len(few) == 30


def test_eif_own_source_id_is_not_a_case_link():
    from backend.windchill_mcp import event_sync
    row = {'Number': '00009', 'ID': 'OR:wt.change2.WTChangeRequest2:1', 'VersionID': 'VR:x:5', 'Name': 'n',
           'State': {'Value': 'OPEN'}, 'AffectedObjects': [{'ID': 'OR:wt.part.WTPart:2'}], 'EIF_SOURCE_ID': 'EIF-IMPACT:CR-2026-000021'}
    assert event_sync.change_to_event(row, occurred_at='2026-12-10T00:00:00Z', question='q')['issue_id'] == '00009'


def test_read_all_stops_on_repeated_page(monkeypatch):
    import asyncio, json
    from backend.windchill_mcp import event_sync
    page = [{'Number': str(i)} for i in range(25)]
    calls = []

    async def call_tool(url, tool, args, headers, transport=None):
        calls.append(args.get('skip'))
        return {'content': [{'type': 'text', 'text': json.dumps({'value': page, '@odata.nextLink': 'next'})}]}
    monkeypatch.setattr(event_sync.client, 'call_tool', call_tool)
    rows = asyncio.run(event_sync.read_all('u', 'wc_query', {'domain': 'ProdMgmt', 'entity_set': 'Parts'}, {}))
    assert len(rows) == 25 and len(calls) == 2
