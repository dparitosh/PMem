import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from backend.windchill_mcp import attribute_sync as a
from backend.windchill_mcp import contract

RCA = {'accepted': True, 'analysis_digest': 'abc123def4567890', 'created_at': '2026-12-10T10:00:00Z', 'evidence': [{'id': 'E1', 'source': 'Windchill', 'text': 'Seat 30.032'}, {'id': 'E2', 'source': 'EIF', 'text': 'Lot'}],
       'analysis': {'problem_statement': {'text': 'Bearing noise'}, 'occurrence_cause': 'C1', 'escape_point': None,
                    'causes': [{'id': 'C1', 'category': 'machine', 'status': 'supported', 'statement': 'Seat out of tolerance'}]},
       'confirmation': None}
SOL = {'accepted': True, 'solution_digest': 'fff000', 'created_at': '2026-12-10T11:00:00Z',
       'solution': {'options': [{'id': 'O1', 'action_type': 'corrective', 'title': 'Regrind seat', 'addresses': ['C1']}],
                    'recommendation': {'options': ['O1'], 'rationale': 'Removes C1.'}}, 'selection': None}


def test_rca_pending_without_approver_then_completed_with_it():
    assert a.rca_attributes('1', RCA, False)['EIF_STATUS'] == 'PENDING'
    done = a.rca_attributes('1', RCA, False, 'Approver')
    assert done['EIF_STATUS'] == 'COMPLETED_INVESTIGATION' and 'C1: Seat out of tolerance' in done['EIF_RCA']
    assert done['EIF_RCA'].startswith('Drafted by the EIF agent on 2026-12-10. Assigned reviewer: Approver (Windchill owner); not yet confirmed.')
    assert 'Confirmed by Approver' not in done['EIF_RCA'] and 'not shown by the evidence' in done['EIF_RCA']
    confirmed = {**RCA, 'confirmation': {'occurrence_cause': 'Seat', 'escape_point': '', 'confirmed_by': 'q.lead', 'confirmed_at': '2026-12-12T08:00:00Z'}}
    assert a.rca_attributes('1', confirmed, False, 'Approver')['EIF_RCA'].startswith('Confirmed by q.lead on 2026-12-12.')
    assert 'C1 [machine, supported]' in done['EIF_INV_SUMMAY']
    assert a.rca_attributes('1', {**RCA, 'accepted': False}, False, 'Approver')['EIF_STATUS'] == 'FAILED'
    assert a.rca_attributes('1', None, True)['EIF_STATUS'] == 'FAILED'


def test_solution_selects_recommendation_under_approver():
    assert a.solution_attributes('1', SOL, False, 'COMPLETED_SOLUTION')['EIF_STATUS'] == 'PENDING'
    done = a.solution_attributes('1', SOL, False, 'COMPLETED_SOLUTION', 'Approver')
    assert done['EIF_STATUS'] == 'COMPLETED_SOLUTION' and 'O1 [corrective] Regrind seat' in done['EIF_SOLU_OPTIONS']
    assert done['EIF_RECOMM_OPTION'].startswith('Proposed by the EIF agent on 2026-12-10: O1. Assigned reviewer: Approver (Windchill owner); not yet selected.')
    assert 'by Approver' not in done['EIF_RECOMM_OPTION']
    selected = {**SOL, 'selection': {'options': ['O1'], 'selected_by': 'q.lead', 'selected_at': '2026-12-12T08:00:00Z'}}
    assert a.solution_attributes('1', selected, False, 'COMPLETED_SOLUTION', 'Approver')['EIF_RECOMM_OPTION'].startswith('Selected: O1 by q.lead')


@pytest.mark.parametrize('agent,result,former', [
    ('rca', RCA, lambda: a.rca_attributes('1', RCA, False, 'O', 'COMPLETED_INVESTIGATION', former=True)),
    ('solution', SOL, lambda: a.solution_attributes('1', SOL, False, 'COMPLETED_IMPLEMENTATION', 'O', former=True))])
def test_a_wording_change_alone_never_rewrites_a_record_in_windchill(monkeypatch, agent, result, former):
    calls = []

    async def call_tool(url, tool, args, headers, transport=None):
        if tool == 'wc_query':
            return {'content': [{'text': json.dumps({'value': [{'LastModified': 'x'}]})}]}
        calls.append(tool)
        return {}
    monkeypatch.setattr(a.client, 'call_tool', call_tool)
    assert ' by O on 2026-12-10.' in str(former())
    settings = SimpleNamespace(agentic_base='http://x', read_token='t', mcp_url='m', outbox_dir=None,
                               eif_solution_status='COMPLETED_IMPLEMENTATION', eif_rca_status='COMPLETED_INVESTIGATION')
    entry = {'kind': 'CAPA', 'number': '1', 'agent': agent, 'status': 'done', 'owner': 'O', 'oid': 'OR:com.ptc.qualitymanagement.capa.CAPA:5',
             'eif_attached': ['EIF-1.pdf'], 'eif_attributes': {'digest': a._digest([agent, former()]), 'status': former()['EIF_STATUS']}}
    run = lambda found: asyncio.run(a.writeback(settings, {'process': {'CAPA:1': entry}}, {}, agent_transport=httpx.MockTransport(lambda r: httpx.Response(200, json=found))))
    assert run(result) == {'unchanged': 1} and calls == []
    reviewed = {'confirmation': {'occurrence_cause': 'Seat', 'confirmed_by': 'q.lead', 'confirmed_at': '2026-12-12'},
                'selection': {'options': ['O1'], 'selected_by': 'q.lead', 'selected_at': '2026-12-12'}}
    assert run({**result, **reviewed}) == {'written': 1}  # a real review is a new result: it is written and its report attached
    assert 'wc_attach_file' in calls and any('-confirmed' in name or '-selected' in name for name in entry['eif_attached'])


def test_reports_name_a_reviewer_only_when_there_is_one(monkeypatch):
    from backend.windchill_mcp import capa_reports
    seen = []
    monkeypatch.setattr(capa_reports.outcome_pdf, 'render_record', lambda meta, content: seen.append(str((meta, content))) or b'')
    capa_reports.rca_report('1', RCA, a.rca_confirmation(RCA, 'Approver'))
    capa_reports.solution_report('1', SOL, a.solution_selection(SOL, 'Approver'))
    assert all('Approved by' not in text and 'Reviewed by Approver' not in text and 'by Approver on' not in text for text in seen)
    assert 'No person has confirmed this yet' in seen[0] and 'No person has selected this yet' in seen[1]
    assert all('Assigned reviewer: Approver (Windchill owner).' in text for text in seen)   # named, never as having reviewed


def test_impact_needs_outcome():
    assert a.impact_attributes('9', {'stage': 'awaiting_approval', 'tracking_id': 't'}, None)['EIF_STATUS'] == 'PENDING'
    outcome = {'eif': {'change_request_number': 'CR-1'}, 'decision': {'disposition': 'approve'}, 'approvals': [{'action': 'accept', 'by': 'x'}]}
    done = a.impact_attributes('9', {'stage': 'attached'}, outcome)
    assert done == {'EIF_STATUS': 'COMPLETED_IMPACT', 'EIF_SOURCE_ID': 'EIF-IMPACT:CR-1', 'EIF_IMPACT_SUMMARY': done['EIF_IMPACT_SUMMARY']}


def test_clip_and_contract():
    assert len(a.clip('x' * 5000)) == 500
    tool, args = contract.eif_attributes_update('CR', 'OR:wt.change2.WTChangeRequest2:1', {'EIF_STATUS': 'PENDING'})
    assert tool == 'wc_write_entity' and args['domain'] == 'ChangeMgmt' and args['method'] == 'PATCH'
    assert args['body'] == {'EIF_STATUS': {'Value': 'PENDING'}}
    _, args = contract.eif_attributes_update('CR', 'OR:wt.change2.WTChangeRequest2:1', {'EIF_STATUS': 'PENDING'}, '#PTC.ChangeMgmt.REQUEST')
    assert args['body']['@odata.type'] == '#PTC.ChangeMgmt.REQUEST'
    assert contract.change_reservation('OR:wt.change2.WTChangeRequest2:1', False)[1]['path'].endswith('/PTC.ChangeMgmt.UndoReservation')
    with pytest.raises(contract.ContractError):
        contract.eif_attributes_update('CR', 'OR:wt.change2.WTChangeRequest2:1', {'EIF_STATUS': 'x', 'EIF_RCA': 'y'})


def test_writeback_attributes_then_attachment_then_status(monkeypatch):
    calls = []

    async def call_tool(url, tool, args, headers, transport=None):
        if tool == 'wc_query':
            return {'content': [{'text': json.dumps({'value': [{'LastModified': '2026-12-10T12:00:00Z'}]})}]}
        calls.append((tool, args))
        return {}
    monkeypatch.setattr(a.client, 'call_tool', call_tool)

    def agent(request):
        return httpx.Response(200, json=RCA)
    settings = SimpleNamespace(agentic_base='http://x', read_token='t', mcp_url='http://m', outbox_dir=None,
                               eif_solution_status='COMPLETED_IMPLEMENTATION', eif_rca_status='COMPLETED_INVESTIGATION')
    state = {'process': {'CAPA:1': {'kind': 'CAPA', 'number': '1', 'agent': 'rca', 'status': 'done', 'owner': 'Approver',
                                    'oid': 'OR:com.ptc.qualitymanagement.capa.CAPA:5'}}}
    run = lambda: asyncio.run(a.writeback(settings, state, {}, agent_transport=httpx.MockTransport(agent)))
    assert run() == {'written': 1}
    (t1, first), (t2, attach), (t3, last) = calls
    assert first['body']['EIF_STATUS'] == {'Value': 'PENDING'} and 'Occurrence cause' in str(first['body']['EIF_RCA'])
    assert t2 == 'wc_attach_file' and attach['object_type'] == 'CAPA' and attach['file_name'].startswith('EIF-RCA-1-')
    assert last['body'] == {'EIF_STATUS': {'Value': 'COMPLETED_INVESTIGATION'}, 'EIF_SOURCE_ID': first['body']['EIF_SOURCE_ID']}
    assert state['eif_writes'] == {'CAPA:1': '2026-12-10T12:00:00Z'} and state['process']['CAPA:1']['eif_attached']
    assert run() == {'unchanged': 1} and len(calls) == 3


def test_failed_attachment_resumes_without_rewriting(monkeypatch):
    calls, refuse = [], {'attach': True}

    async def call_tool(url, tool, args, headers, transport=None):
        if tool == 'wc_query':
            return {'content': [{'text': json.dumps({'value': [{'LastModified': 'x'}]})}]}
        calls.append(tool)
        return {'isError': True, 'content': [{'text': 'busy'}]} if tool == 'wc_attach_file' and refuse['attach'] else {}
    monkeypatch.setattr(a.client, 'call_tool', call_tool)
    settings = SimpleNamespace(agentic_base='http://x', read_token='t', mcp_url='m', outbox_dir=None,
                               eif_solution_status='COMPLETED_IMPLEMENTATION', eif_rca_status='COMPLETED_INVESTIGATION')
    state = {'process': {'CAPA:1': {'kind': 'CAPA', 'number': '1', 'agent': 'rca', 'status': 'done', 'owner': 'O',
                                    'oid': 'OR:com.ptc.qualitymanagement.capa.CAPA:5'}}}
    run = lambda: asyncio.run(a.writeback(settings, state, {}, agent_transport=httpx.MockTransport(lambda r: httpx.Response(200, json=RCA))))
    assert run() == {'failed': 1} and calls == ['wc_write_entity', 'wc_attach_file']
    refuse['attach'] = False
    assert run() == {'written': 1} and calls[2:] == ['wc_attach_file', 'wc_write_entity']


def test_change_write_reserves_and_releases(monkeypatch):
    calls = []

    async def call_tool(url, tool, args, headers, transport=None):
        calls.append(args.get('path', '').rsplit('.', 1)[-1] if tool == 'wc_invoke_action' else 'PATCH')
        return {'isError': True} if calls[-1] == 'PATCH' else {}
    monkeypatch.setattr(a.client, 'call_tool', call_tool)
    entry = {'kind': 'CR', 'number': '9', 'oid': 'OR:wt.change2.WTChangeRequest2:1', 'odata_type': '#PTC.ChangeMgmt.REQUEST'}
    result = asyncio.run(a._write(SimpleNamespace(mcp_url='m'), entry, {'EIF_STATUS': 'PENDING'}, {}, None))
    assert result['isError'] and calls == ['Reserve', 'PATCH', 'UndoReservation']


def test_own_write_is_not_an_edit():
    from backend.windchill_mcp import poller
    state = {'eif_writes': {'CR:9': '2026-12-10T12:00:00Z'}}
    assert poller.own_write(state, 'CR', '9', '2026-12-10T12:00:00Z')
    assert not poller.own_write(state, 'CR', '9', '2026-12-10T12:05:00Z') and not poller.own_write({}, 'CR', '9', 'x')


def test_refused_write_gives_up_after_three(monkeypatch):
    async def call_tool(url, tool, args, headers, transport=None):
        return {'isError': True, 'content': [{'text': 'HTTP 400'}]}
    monkeypatch.setattr(a.client, 'call_tool', call_tool)
    settings = SimpleNamespace(agentic_base='http://x', read_token='t', mcp_url='m', outbox_dir=None, eif_solution_status='COMPLETED_IMPLEMENTATION', eif_rca_status='COMPLETED_INVESTIGATION')
    state = {'process': {'CAPA:1': {'kind': 'CAPA', 'number': '1', 'agent': 'rca', 'status': 'done', 'owner': 'O',
                                    'oid': 'OR:com.ptc.qualitymanagement.capa.CAPA:5'}}}
    run = lambda: asyncio.run(a.writeback(settings, state, {}, agent_transport=httpx.MockTransport(lambda r: httpx.Response(200, json=RCA))))
    assert [run(), run(), run(), run()] == [{'failed': 1}] * 3 + [{'gave_up': 1}]
    assert state['process']['CAPA:1']['eif_attribute_failures']['count'] == 3


def test_failed_after_completed_clears_text(monkeypatch):
    calls = []

    async def call_tool(url, tool, args, headers, transport=None):
        if tool == 'wc_query':
            return {'content': [{'text': json.dumps({'value': [{'LastModified': '2026-12-10T12:00:00Z'}]})}]}
        calls.append(args['body'])
        return {}
    monkeypatch.setattr(a.client, 'call_tool', call_tool)
    settings = SimpleNamespace(agentic_base='http://x', read_token='t', mcp_url='m', outbox_dir=None, eif_solution_status='COMPLETED_IMPLEMENTATION', eif_rca_status='COMPLETED_INVESTIGATION')
    entry = {'kind': 'CAPA', 'number': '1', 'agent': 'rca', 'status': 'done', 'owner': 'O', 'oid': 'OR:com.ptc.qualitymanagement.capa.CAPA:5',
             'eif_attributes': {'digest': 'old', 'status': 'COMPLETED_RCA'}}
    rejected = {**RCA, 'accepted': False}
    asyncio.run(a.writeback(settings, {'process': {'CAPA:1': entry}}, {}, agent_transport=httpx.MockTransport(lambda r: httpx.Response(200, json=rejected))))
    assert calls[0]['EIF_STATUS'] == {'Value': 'FAILED'} and calls[0]['EIF_INV_SUMMAY'] is None and calls[0]['EIF_RCA'] is None


def test_rca_status_is_configurable():
    assert a.rca_attributes('1', RCA, False, 'O', 'COMPLETED_INVESTIGATION')['EIF_STATUS'] == 'COMPLETED_INVESTIGATION'


def test_clip_counts_utf8_bytes():
    text = a.clip('±' * 400)          # 800 bytes
    assert len(text.encode('utf-8')) <= 500 and text.endswith('(full report in EIF)')


def test_without_attach_completed_stays_pending(monkeypatch):
    calls = []

    async def call_tool(url, tool, args, headers, transport=None):
        if tool == 'wc_query':
            return {'content': [{'text': json.dumps({'value': [{'LastModified': 'x'}]})}]}
        calls.append(tool)
        return {}
    monkeypatch.setattr(a.client, 'call_tool', call_tool)
    settings = SimpleNamespace(agentic_base='http://x', read_token='t', mcp_url='m', outbox_dir=None,
                               eif_solution_status='COMPLETED_IMPLEMENTATION', eif_rca_status='COMPLETED_INVESTIGATION')
    state = {'process': {'CAPA:1': {'kind': 'CAPA', 'number': '1', 'agent': 'rca', 'status': 'done', 'owner': 'O',
                                    'oid': 'OR:com.ptc.qualitymanagement.capa.CAPA:5'}}}
    assert asyncio.run(a.writeback(settings, state, {}, agent_transport=httpx.MockTransport(lambda r: httpx.Response(200, json=RCA)),
                                   attach=False)) == {'written': 1}
    assert calls == ['wc_write_entity'] and state['process']['CAPA:1']['eif_attributes']['status'] == 'PENDING'


def test_one_bad_record_does_not_stop_others(monkeypatch):
    async def boom(*args, **kwargs):
        raise KeyError('x')
    monkeypatch.setattr(a, 'values_for', boom)
    state = {'process': {'CAPA:1': {'kind': 'CAPA', 'number': '1', 'agent': 'rca', 'oid': 'o'},
                         'CAPA:2': {'kind': 'CAPA', 'number': '2', 'agent': 'rca', 'oid': 'o'}}}
    assert asyncio.run(a.writeback(SimpleNamespace(), state, {})) == {'error': 2}


def test_own_write_survives_restart_and_late_lastmodified(tmp_path):
    from backend.windchill_mcp import orchestrator, poller
    row = {'Number': '9', 'Name': 'n', 'LastModified': '2026-12-10T12:05:00Z'}
    state = {'eif_writes': {'CR:9': '2026-12-10T12:00:00Z'}, 'changes': {},
             'process': {'CR:9': {'modified': orchestrator.content_fingerprint(row), 'eif_attributes': {'status': 'PENDING'}}}}
    path = tmp_path / 's.json'
    poller.save_state(path, state)
    loaded = poller.load_state(path)
    assert loaded['eif_writes'] == state['eif_writes']
    assert poller.own_write(loaded, 'CR', '9', '2026-12-10T12:00:00Z')
    assert poller.own_write(loaded, 'CR', '9', '2026-12-10T12:05:00Z', row)
    assert not poller.own_write(loaded, 'CR', '9', '2026-12-10T12:05:00Z', {**row, 'Name': 'edited'})
    assert not poller.own_write({'eif_writes': {}, 'process': {}}, 'CR', '9', 'x', row)


def _attach_once(monkeypatch, listing):
    """Runs _attach for one CAPA report; `listing(sent)` is Windchill's attachment list after `sent` uploads."""
    from backend.windchill_mcp import outcome_files
    sent = []

    async def call_tool(url, tool, args, headers, transport=None):
        sent.append(args['file_name'])
        return {}

    async def attachments(url, numbers, headers, transport=None, kind='CR'):
        assert kind == 'CAPA'
        return {'1': listing(sent)}
    monkeypatch.setattr(a.client, 'call_tool', call_tool)
    monkeypatch.setattr(outcome_files, 'attachments', attachments)
    entry = {'kind': 'CAPA', 'number': '1'}
    problem = asyncio.run(a._attach(SimpleNamespace(mcp_url='m'), {}, entry, lambda: ('EIF-RCA-1-ab.pdf', b'%PDF'), {}, None))
    return problem, entry.get('eif_attached'), sent


def test_a_capa_report_counts_as_attached_only_when_windchill_lists_it(monkeypatch):
    there = {'FileName': 'EIF-RCA-1-ab.pdf', 'FileSize': 4}
    assert _attach_once(monkeypatch, lambda sent: [there] if sent else []) == ('', ['EIF-RCA-1-ab.pdf'], ['EIF-RCA-1-ab.pdf'])
    problem, attached, _ = _attach_once(monkeypatch, lambda sent: [])
    assert 'does not list it' in problem and attached is None
    problem, attached, sent = _attach_once(monkeypatch, lambda sent: [{**there, 'FileSize': 9}])   # an earlier try got through
    assert problem == '' and attached == ['EIF-RCA-1-ab.pdf'] and sent == []


def test_agent_check_names_capa_reports_missing_in_windchill(monkeypatch):
    from backend.windchill_mcp import acceptance, outcome_files

    async def attachments(*_args): return {'1': [{'FileName': 'a.pdf', 'FileSize': 1}], '2': [{'FileName': 'c.pdf', 'FileSize': 1}]}
    monkeypatch.setattr(outcome_files, 'attachments', attachments)

    def check(*entries):
        report = acceptance.Report()
        state = {'process': {str(i): e for i, e in enumerate(entries)}}
        asyncio.run(acceptance.check_capa_reports(report, SimpleNamespace(mcp_url='m'), state, {}))
        return [(r['outcome'], r['detail']) for r in report.rows]
    one = {'kind': 'CAPA', 'number': '1', 'eif_attached': ['a.pdf', 'b.pdf']}
    two = {'kind': 'CAPA', 'number': '2', 'eif_attached': ['c.pdf']}
    (outcome, detail), = check(one, two)
    assert outcome == 'WARN' and detail.startswith('2 of 3') and '1: b.pdf.' in detail
    assert check(two) == [('PASS', '1 of 1 CAPA report(s) EIF attached are in Windchill.')]
    assert check() == []


def test_a_requested_rerun_that_is_retried_does_not_put_the_old_result_back(monkeypatch):
    async def values_for(*_args): raise AssertionError('not read while the run is retried')
    monkeypatch.setattr(a, 'values_for', values_for)
    counts = {}
    entry = {'kind': 'CAPA', 'number': '1', 'agent': 'solution', 'status': 'failed', 'attempts': 1, 'eif_reset': 't'}
    asyncio.run(a._one(SimpleNamespace(), {}, 'CAPA:1', entry, {}, None, None, True, counts))
    assert counts == {'rerun_pending': 1}


def test_former_reviewer_wording_is_corrected_when_read_unless_someone_reviewed():
    rca = a.rca_attributes('1', RCA, False, 'Site, Administrator', former=True)
    sol = a.solution_attributes('1', SOL, False, 'COMPLETED_IMPLEMENTATION', 'Site, Administrator', former=True)
    row = {'Number': '1', 'EIF_RCA': rca['EIF_RCA'], 'EIF_RECOMM_OPTION': sol['EIF_RECOMM_OPTION']}

    def read(r, s):
        async def stored(path): return r if path == 'rca/CAPA/1' else s
        return asyncio.run(a.with_current_review(row, '1', stored))
    fixed = read(RCA, SOL)
    assert 'Administrator' not in str(fixed) and 'Not yet confirmed by a reviewer.' in fixed['EIF_RCA']
    assert fixed['EIF_RECOMM_OPTION'].startswith('Proposed by the EIF agent on 2026-12-10: O1. Not yet selected by a reviewer.')
    assert 'EIF recommended: O1. Removes C1.' in fixed['EIF_RECOMM_OPTION']
    assert read({**RCA, 'confirmation': {'confirmed_by': 'q'}}, {**SOL, 'selection': {'selected_by': 'q'}}) == row   # a real review
    assert read(None, None) == row                                                         # EIF does not hold the result
    assert read({**RCA, 'created_at': '2026-12-11'}, {**SOL, 'created_at': '2026-12-11'}) == row   # another result


def _former_capa(monkeypatch, filler=''):
    """One completed CAPA in Windchill with the former sentences, and EIF holding the unreviewed results."""
    rca = {**RCA, 'analysis': {**RCA['analysis'], 'causes': [{**RCA['analysis']['causes'][0], 'statement': 'Seat out of tolerance' + filler}]}}
    row = {'ID': 'OR:capa:1', 'Number': '1', 'EIF_STATUS': {'Value': 'COMPLETED_IMPLEMENTATION'}, 'Description': 'typed by a person',
           'EIF_RCA': 'Occurrence cause: C1: Seat' + filler + '\nConfirmed by Site, Administrator on 2026-12-10.',
           'EIF_RECOMM_OPTION': a.solution_attributes('1', SOL, False, 'X', 'Site, Administrator', former=True)['EIF_RECOMM_OPTION']}
    writes, down = [], []

    async def read_all(url, tool, args, headers, transport=None):
        if down:
            raise a.client.WindchillMCPError('Windchill MCP returned HTTP 500 when connecting')
        return [dict(row)]

    async def write(settings, entry, values, headers, transport):
        writes.append(values)
        row.update({k: v for k, v in values.items() if k != 'EIF_STATUS'})
        return {}

    async def stored(settings, path, transport): return rca if path.startswith('rca/') else SOL

    async def modified(*_): return 'T2'
    from backend.windchill_mcp import event_sync
    monkeypatch.setattr(event_sync, 'read_all', read_all)
    for name, fake in (('_write', write), ('_stored', stored), ('_modified_after', modified)):
        monkeypatch.setattr(a, name, fake)
    entry = {'kind': 'CAPA', 'number': '1', 'oid': 'OR:capa:1', 'eif_attributes': {'digest': 'd', 'status': 'COMPLETED_IMPLEMENTATION'}}
    state = {'process': {'CAPA:1': entry}}
    return state, entry, writes, down, lambda: asyncio.run(a.correct_former_reviews(SimpleNamespace(mcp_url='http://mcp.example'), state, {}))


def test_the_poller_corrects_only_the_review_sentence_and_only_once(monkeypatch):
    state, entry, writes, _, run = _former_capa(monkeypatch)
    assert run() == {'corrected': 1} and run() == {} and len(writes) == 1
    assert set(writes[0]) == {'EIF_STATUS', 'EIF_RCA', 'EIF_RECOMM_OPTION'} and writes[0]['EIF_STATUS'] == 'COMPLETED_IMPLEMENTATION'
    assert writes[0]['EIF_RCA'].startswith('Occurrence cause: C1: Seat') and 'Administrator' not in str(writes[0])
    assert 'Confirmed by Site, Administrator' in entry['review_text']['former']['EIF_RCA']
    assert entry['eif_attributes']['digest'] == 'd' and state['eif_writes'] == {'CAPA:1': 'T2'}   # nothing is sent or run again


def test_the_corrected_sentence_survives_the_length_limit(monkeypatch):
    _, _, writes, _, run = _former_capa(monkeypatch, filler=' x' * 220)
    run()
    assert 'Not yet confirmed by a reviewer.' in writes[0]['EIF_RCA'] and len(writes[0]['EIF_RCA'].encode()) <= 500


def test_an_outage_does_not_use_up_the_tries(monkeypatch):
    _, entry, writes, down, run = _former_capa(monkeypatch)
    down.append(1)
    assert [run() for _ in range(5)] == [{'failed': 1}] * 5 and not writes
    down.clear()
    assert run() == {'corrected': 1}
    entry.pop('review_text')
    assert run() == {'already_right': 1} and len(writes) == 1
