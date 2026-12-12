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
    assert tool == 'wc_query' and args['filter'] == 'LastModified gt 2026-11-30T00:00:00Z'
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
    # Windchill filters by day, so the reply also holds changes from before the checkpoint; only later ones are new.
    rows = [{'Number': '00004', 'LastModified': '2026-11-30T09:00:00Z'}, {'Number': '00008', 'LastModified': '2026-12-08T10:00:00Z'},
            {'Number': 'bad number!', 'LastModified': 'x'}]

    def handler(request):
        body = json.loads(request.content)
        if body.get('method') == 'initialize':
            return httpx.Response(200, json={'jsonrpc': '2.0', 'id': 1, 'result': {}}, headers={'mcp-session-id': 's'})
        if body.get('method') != 'tools/call':
            return httpx.Response(202)
        assert body['params']['arguments']['filter'] == 'LastModified gt 2026-11-30T00:00:00Z'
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


def test_completed_decision_writes_json_checksum_and_pdf_to_the_outbox(tmp_path):
    import hashlib
    settings = _settings(tmp_path, WINDCHILL_OUTBOX_DIR=str(tmp_path / 'outbox'))
    tid = event_sync.tracking_id_for('windchill-prod', '00008-v1')
    state = {'checkpoint': '', 'changes': {'00008': {'stage': 'decision_started', 'tracking_id': tid, 'processing_change_id': 'p1'}}}
    decision = {'tracking_id': tid,
                'decision': {'run_id': 'goal-1', 'completed_at': '2026-12-09T10:00:00Z',
                             'result': {'disposition': 'recommend', 'summary': 'Correct the seat', 'recommendation': {'option_iri': 'urn:eif:option:OPT-B'},
                                        'rationale': 'Both findings verified', 'next_action': 'Release in Windchill',
                                        'source_references': ['QIF-117-001', '0000010008']}},
                'decision_case': {'change_request_number': 'CR-2026-000012', 'change_order_number': 'CO-2026-000009', 'source_issue_id': 'CHG-INV-031',
                                  'affected_item': {'id': 'OR:wt.change2.WTChangeRequest2:340727', 'revision': 'v340726'}}}

    def handler(request):
        if request.url.path.endswith('/decision'):
            return httpx.Response(200, json=decision)
        return httpx.Response(200, json={'change_request': {'history': [
            {'action': 'submit', 'actor': 'svc'}, {'action': 'accept', 'actor': 'reviewer', 'at': 't1'}, {'action': 'authorize', 'actor': 'authorizer', 'at': 't2'}]}})

    asyncio.run(poller.advance(settings, state, transport=httpx.MockTransport(handler)))
    item = state['changes']['00008']
    outbox = tmp_path / 'outbox'
    content = (outbox / '00008-v340726.json').read_bytes()
    assert item['stage'] == 'outcome_written' and item['outcome_sha256'] == hashlib.sha256(content).hexdigest()
    assert (outbox / '00008-v340726.json.sha256').read_text().startswith(item['outcome_sha256'])
    document = json.loads(content)
    assert document['windchill'] == {'change_number': '00008', 'object_id': 'OR:wt.change2.WTChangeRequest2:340727', 'iteration': 'v340726'}
    assert [a['action'] for a in document['approvals']] == ['accept', 'authorize'] and document['advisory_only'] is True
    assert (outbox / '00008-v340726.pdf').read_bytes().startswith(b'%PDF')
    assert not list(outbox.glob('*.part'))


def test_unfinished_decision_writes_nothing(tmp_path):
    settings = _settings(tmp_path, WINDCHILL_OUTBOX_DIR=str(tmp_path / 'outbox'))
    state = {'checkpoint': '', 'changes': {'00008': {'stage': 'decision_started', 'tracking_id': 'plm-x'}}}
    handler = lambda request: httpx.Response(200, json={'decision': {'run_id': 'g', 'completed_at': None}})
    asyncio.run(poller.advance(settings, state, transport=httpx.MockTransport(handler)))
    assert state['changes']['00008']['stage'] == 'decision_started' and not (tmp_path / 'outbox').exists()


def _outbox(tmp_path):
    import hashlib
    box = tmp_path / 'outbox'
    box.mkdir()
    (box / '00008-A.1.json').write_bytes(b'{"contract": "eif-windchill-outcome-v1"}')
    (box / '00008-A.1.pdf').write_bytes(b'%PDF-1.4')
    return box, hashlib.sha256(b'{"contract": "eif-windchill-outcome-v1"}').hexdigest()


def _attach_handler(calls, refuse=False, listing=None):
    """`listing()` gives Windchill's change rows with attachments; without it the attachment list is unreadable."""
    def handler(request):
        body = json.loads(request.content)
        if body.get('method') == 'initialize':
            return httpx.Response(200, json={'jsonrpc': '2.0', 'id': 1, 'result': {}}, headers={'mcp-session-id': 's'})
        if body.get('method') != 'tools/call':
            return httpx.Response(202)
        if body['params']['name'] == 'wc_query':
            text = json.dumps({'value': listing()}) if listing else 'unreadable'
            return httpx.Response(200, json={'jsonrpc': '2.0', 'id': body['id'], 'result': {'content': [{'type': 'text', 'text': text}]}})
        calls.append(body['params'])
        return httpx.Response(200, json={'jsonrpc': '2.0', 'id': body['id'],
                                         'result': {'isError': refuse, 'content': [{'type': 'text', 'text': 'ok'}]}})
    return handler


def test_attach_is_off_by_default_and_needs_outbox(tmp_path):
    assert _settings(tmp_path).attach_enabled is False
    with pytest.raises(poller.SettingsError):
        _settings(tmp_path, WINDCHILL_ATTACH_ENABLED='true')
    with pytest.raises(poller.SettingsError):
        _settings(tmp_path, WINDCHILL_ATTACH_ENABLED='yes', WINDCHILL_OUTBOX_DIR=str(tmp_path))
    with pytest.raises(poller.SettingsError):
        _settings(tmp_path, WINDCHILL_ATTACH_OBJECT_TYPE='PART', WINDCHILL_OUTBOX_DIR=str(tmp_path))


def test_attach_sends_json_and_pdf_once(tmp_path):
    box, digest = _outbox(tmp_path)
    settings = _settings(tmp_path, WINDCHILL_ATTACH_ENABLED='true', WINDCHILL_OUTBOX_DIR=str(box))
    item = {'stage': 'outcome_written', 'outcome_file': '00008-A.1.json', 'outcome_sha256': digest}
    calls = []
    asyncio.run(poller.attach_outcome(settings, '00008', item, {}, transport=httpx.MockTransport(_attach_handler(calls))))
    assert [c['arguments']['file_name'] for c in calls] == ['00008-A.1.json', '00008-A.1.pdf']
    assert all(c['name'] == 'wc_attach_file' and c['arguments']['object_type'] == 'CR' and c['arguments']['number'] == '00008' for c in calls)
    assert item['stage'] == 'attached'
    asyncio.run(poller.attach_outcome(settings, '00008', item, {}, transport=httpx.MockTransport(_attach_handler(calls))))
    assert len(calls) == 2


def _rows(*files):
    return [{'Number': '00008', 'Attachments': [{'FileName': n, 'FileSize': s} for n, s in files]}]


def _attach(settings, item, calls, listing):
    asyncio.run(poller.attach_outcome(settings, '00008', item, {}, transport=httpx.MockTransport(_attach_handler(calls, listing=listing))))


def test_attached_means_windchill_lists_both_files(tmp_path):
    box, digest = _outbox(tmp_path)
    settings = _settings(tmp_path, WINDCHILL_ATTACH_ENABLED='true', WINDCHILL_OUTBOX_DIR=str(box))
    sizes = [(f.name, f.stat().st_size) for f in sorted(box.iterdir())]
    calls = []
    item = {'stage': 'outcome_written', 'outcome_file': '00008-A.1.json', 'outcome_sha256': digest}
    _attach(settings, item, calls, lambda: _rows(*sizes[:len(calls)]))          # listed as they arrive
    assert item['stage'] == 'attached' and len(calls) == 2
    again = {'stage': 'outcome_written', 'outcome_file': '00008-A.1.json', 'outcome_sha256': digest}
    _attach(settings, again, calls, lambda: _rows(('00008-A.1-1.json', sizes[0][1]), sizes[1]))
    assert again['stage'] == 'attached' and len(calls) == 2                       # already there: nothing is sent


def test_a_file_windchill_does_not_list_is_not_called_attached(tmp_path):
    box, digest = _outbox(tmp_path)
    settings = _settings(tmp_path, WINDCHILL_ATTACH_ENABLED='true', WINDCHILL_OUTBOX_DIR=str(box))
    calls = []
    item = {'stage': 'outcome_written', 'outcome_file': '00008-A.1.json', 'outcome_sha256': digest}
    older = lambda: _rows(('00008-A.1.json', 1), ('00008-A.1.pdf', 1))
    _attach(settings, item, calls, older)
    assert item['stage'] == 'outcome_written' and item['attached'] == []
    _attach(settings, item, calls, older)
    _attach(settings, item, calls, older)
    assert item['stage'] == 'needs_review' and len(calls) == 6                    # bounded, then a person looks


def test_a_change_deleted_in_windchill_is_not_attached(tmp_path):
    box, digest = _outbox(tmp_path)
    settings = _settings(tmp_path, WINDCHILL_ATTACH_ENABLED='true', WINDCHILL_OUTBOX_DIR=str(box))
    calls = []
    item = {'stage': 'outcome_written', 'outcome_file': '00008-A.1.json', 'outcome_sha256': digest}
    _attach(settings, item, calls, lambda: [])
    assert calls == [] and item['stage'] == 'needs_review' and 'no longer in Windchill' in item['detail']


def test_each_different_outcome_gets_its_own_name(tmp_path):
    import hashlib
    from backend.windchill_mcp import outcome_files
    sha = lambda b: hashlib.sha256(b).hexdigest()
    assert outcome_files.stem_for(tmp_path, '9-v1', sha(b'a')) == '9-v1'
    (tmp_path / '9-v1.json').write_bytes(b'a')
    assert outcome_files.stem_for(tmp_path, '9-v1', sha(b'a')) == '9-v1'
    assert outcome_files.stem_for(tmp_path, '9-v1', sha(b'b')) == '9-v1-r2'
    (tmp_path / '9-v1-r2.json').write_bytes(b'b')
    assert outcome_files.stem_for(tmp_path, '9-v1', sha(b'b')) == '9-v1-r2'
    assert outcome_files.stem_for(tmp_path, '9-v1', sha(b'a')) == '9-v1-r3'       # the latest file is always the current one
    assert [outcome_files.revision_of(s) for s in ('9-v1', '9-v1-r2')] == [1, 2]


def test_agent_check_reports_stale_and_deleted_attachments(tmp_path, monkeypatch):
    from backend.windchill_mcp import acceptance, outcome_files
    box, _ = _outbox(tmp_path)
    settings = _settings(tmp_path, WINDCHILL_ATTACH_ENABLED='true', WINDCHILL_OUTBOX_DIR=str(box))
    item = {'stage': 'attached', 'outcome_file': '00008-A.1.json'}
    async def listed(*_args): return {'00008': [{'FileName': '00008-A.1.json', 'FileSize': 1}]}
    monkeypatch.setattr(outcome_files, 'attachments', listed)
    report = acceptance.Report()
    asyncio.run(acceptance.check_attachments(report, settings, {'changes': {'00008': item, '7': dict(item)}}, {}))
    assert [r['outcome'] for r in report.rows] == ['WARN', 'WARN']
    assert 'Missing or older files: 00008' in report.rows[0]['detail'] and 'No longer in Windchill' in report.rows[1]['detail']


def test_attach_refused_or_tampered_is_not_marked_attached(tmp_path):
    box, digest = _outbox(tmp_path)
    settings = _settings(tmp_path, WINDCHILL_ATTACH_ENABLED='true', WINDCHILL_OUTBOX_DIR=str(box))
    item = {'stage': 'outcome_written', 'outcome_file': '00008-A.1.json', 'outcome_sha256': digest}
    asyncio.run(poller.attach_outcome(settings, '00008', item, {}, transport=httpx.MockTransport(_attach_handler([], refuse=True))))
    assert item['stage'] == 'outcome_written' and not item.get('attached')
    item['outcome_sha256'] = '0' * 64
    calls = []
    asyncio.run(poller.attach_outcome(settings, '00008', item, {}, transport=httpx.MockTransport(_attach_handler(calls))))
    assert calls == [] and item['stage'] == 'needs_review'


def test_advance_does_not_attach_when_disabled(tmp_path):
    box, digest = _outbox(tmp_path)
    settings = _settings(tmp_path, WINDCHILL_OUTBOX_DIR=str(box))
    state = {'checkpoint': '', 'changes': {'00008': {'stage': 'outcome_written', 'tracking_id': 't', 'outcome_file': '00008-A.1.json', 'outcome_sha256': digest}}}
    calls = []
    asyncio.run(poller.advance(settings, state, transport=httpx.MockTransport(_attach_handler(calls)), mcp_headers={}))
    assert calls == [] and state['changes']['00008']['stage'] == 'outcome_written'


def test_new_event_for_known_change_restarts_and_keeps_history():
    state = {'checkpoint': '', 'changes': {'00008': {'stage': 'needs_review', 'tracking_id': 'plm-old'}}}
    poller.record_result(state, event_sync.SubmitResult('00008', 'accepted', tracking_id='plm-old', affected_parts=('SHAFT-1500',)))
    assert state['changes']['00008']['stage'] == 'needs_review' and state['changes']['00008']['parts'] == ['SHAFT-1500']
    poller.record_result(state, event_sync.SubmitResult('00008', 'accepted', tracking_id='plm-new', affected_parts=('SHAFT-1500',)))
    item = state['changes']['00008']
    assert item['stage'] == 'recorded' and item['tracking_id'] == 'plm-new' and item['previous'] == ['plm-old']


def test_edited_capa_requeues_changes_sharing_a_part(tmp_path):
    settings = _settings(tmp_path)
    state = {'checkpoint': '2026-12-08T00:00:00Z', 'capa_checkpoint': '2026-12-08T00:00:00Z', 'changes': {
        '00008': {'stage': 'needs_review', 'tracking_id': 'a', 'parts': ['SHAFT-1500', 'OP-020']},
        '00010': {'stage': 'awaiting_approval', 'tracking_id': 'b', 'parts': ['HS-200003']},
        '00011': {'stage': 'awaiting_approval', 'tracking_id': 'c'}}}
    capas = [{'Number': '0000010008', 'LastModified': '2026-12-09T18:00:00Z', 'AffectedObjects': [{'Number': 'SHAFT-1500'}, {'Number': 'IM-1500'}]},
             {'Number': '0000000006', 'LastModified': '2026-12-02T15:16:17Z', 'AffectedObjects': [{'Number': 'HS-200003'}]}]

    def handler(request):
        body = json.loads(request.content)
        if body.get('method') == 'initialize':
            return httpx.Response(200, json={'jsonrpc': '2.0', 'id': 1, 'result': {}}, headers={'mcp-session-id': 's'})
        if body.get('method') != 'tools/call':
            return httpx.Response(202)
        args = body['params']['arguments']
        assert body['params']['name'] == 'wc_query' and args['domain'] == 'CAPA' and args['orderby'] == 'LastModified desc'
        return httpx.Response(200, json={'jsonrpc': '2.0', 'id': body['id'],
                                         'result': {'content': [{'type': 'text', 'text': json.dumps({'value': capas})}]}})
    found = asyncio.run(poller.changes_for_edited_capas(settings, state, {}, transport=httpx.MockTransport(handler)))
    assert found == ['00008', '00011'] and state['capa_checkpoint'] == '2026-12-09T18:00:00Z'


def test_changed_capas_query_is_validated():
    tool, args = contract.changed_capas('2026-12-01T00:00:00Z')
    assert tool == 'wc_query' and args['entity_set'] == 'CAPAs'
    with pytest.raises(contract.ContractError):
        contract.changed_capas("x' or 1 eq 1")


def test_run_reads_an_edited_known_change_again(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    poller.save_state(settings.state_file, {'checkpoint': '2026-12-08T00:00:00Z', 'changes': {'00008': {'stage': 'needs_review', 'tracking_id': 'plm-old'}}})
    sent = []

    async def discover(*_a, **_k): return ['00008']
    async def capas(*_a, **_k): return ['00008']
    async def submit(numbers, **_k):
        sent.append(list(numbers))
        return [event_sync.SubmitResult('00008', 'accepted', tracking_id='plm-new', affected_parts=('SHAFT-1500',))]
    async def nothing(*_a, **_k): return []
    async def advance(*_a, **_k): return poller.Counter()
    async def token(): return ''
    async def no_sleep(_s): return None
    monkeypatch.setattr(poller, 'discover_changes', discover)
    monkeypatch.setattr(poller, 'changes_for_edited_capas', capas)
    monkeypatch.setattr(poller.event_sync, 'submit_changes', submit)
    monkeypatch.setattr(poller, 'poll_cycle', nothing)
    monkeypatch.setattr(poller, 'advance', advance)
    asyncio.run(poller.run(settings, token_provider=token, cycles=1, sleep=no_sleep))
    assert sent == [['00008']]
    item = poller.load_state(settings.state_file)['changes']['00008']
    assert item['tracking_id'] == 'plm-new' and item['stage'] == 'recorded' and item['previous'] == ['plm-old']


def test_confirmed_escape_point_requeues_pending_change_once(tmp_path):
    settings = _settings(tmp_path)
    state = {'changes': {'00008': {'stage': 'needs_review', 'case_id': 'CHG-INV-031', 'parts': ['SHAFT-1500']},
                         '00004': {'stage': 'outcome_written', 'case_id': 'CHG-INV-031'}}}
    confirmation = {'text': 'final inspection skipped the shaft diameter', 'confirmed_by': 'q.lead', 'confirmed_at': '2026-12-09T20:00:00Z'}

    def handler(request):
        assert request.headers['authorization'] == 'Bearer read-t'
        return httpx.Response(200, json={'escape_point': {'confirmation': confirmation}})
    transport = httpx.MockTransport(handler)
    assert asyncio.run(poller.changes_with_new_escape_point(settings, state, transport)) == ['00008']
    assert asyncio.run(poller.changes_with_new_escape_point(settings, state, transport)) == []
    assert state['changes']['00008']['escape_by'] == 'q.lead'


def test_escape_write_is_off_by_default(tmp_path):
    assert _settings(tmp_path).escape_write_enabled is False
    assert _settings(tmp_path, WINDCHILL_ESCAPE_WRITE_ENABLED='true').escape_write_enabled is True
    with pytest.raises(poller.SettingsError):
        _settings(tmp_path, WINDCHILL_ESCAPE_WRITE_ENABLED='yes')


def test_confirmed_escape_point_written_once_to_capa_without_one(tmp_path):
    settings = _settings(tmp_path, WINDCHILL_ESCAPE_WRITE_ENABLED='true')
    state = {'changes': {'00008': {'parts': ['SHAFT-1500'], 'escape_text': 'final inspection skipped the diameter',
                                   'escape_by': 'q.lead', 'escape_confirmed_at': '2026-12-09T20:00:00Z'}}}
    rows = [{'Number': '0000010008', 'ID': 'OR:com.ptc.qualitymanagement.capa.CAPARequest:1', 'Description': 'Shaft overheating',
             'AffectedObjects': [{'Number': 'SHAFT-1500'}]},
            {'Number': '0000000006', 'ID': 'OR:com.ptc.qualitymanagement.capa.CAPARequest:2', 'AffectedObjects': [{'Number': 'HS-1'}]}]
    calls = []

    def handler(request):
        body = json.loads(request.content)
        if body.get('method') == 'initialize':
            return httpx.Response(200, json={'jsonrpc': '2.0', 'id': 1, 'result': {}}, headers={'mcp-session-id': 's'})
        if body.get('method') != 'tools/call':
            return httpx.Response(202)
        calls.append(body['params'])
        text = json.dumps({'value': rows}) if body['params']['name'] == 'wc_query' else 'ok'
        return httpx.Response(200, json={'jsonrpc': '2.0', 'id': body['id'], 'result': {'content': [{'type': 'text', 'text': text}]}})
    transport = httpx.MockTransport(handler)
    asyncio.run(poller.write_confirmed_escape_points(settings, state, ['00008'], {}, transport))
    asyncio.run(poller.write_confirmed_escape_points(settings, state, ['00008'], {}, transport))
    writes = [c for c in calls if c['name'] == 'wc_write_entity']
    assert len(writes) == 1 and "CAPARequest:1" in writes[0]['arguments']['path']
    assert writes[0]['arguments']['body']['Description'] == ('Shaft overheating\nEscape point: final inspection skipped the diameter '
                                                            '(proposed by EIF, confirmed by q.lead, 2026-12-09)')
    assert state['changes']['00008']['escape_written'] == ['0000010008']


def test_reread_requests_are_queued_validated_and_taken_once(tmp_path):
    settings = _settings(tmp_path)
    assert poller.request_reread(settings, ['00008', "x' or 1", '00008']) == ['00008', '00008']
    assert poller.take_reread_requests(settings) == ['00008']
    assert poller.take_reread_requests(settings) == []


def test_capa_checkpoint_survives_a_restart(tmp_path):
    settings = _settings(tmp_path)
    poller.save_state(settings.state_file, {'checkpoint': '2026-12-10T04:03:38Z', 'capa_checkpoint': '2026-12-10T03:56:41Z', 'changes': {}})
    assert poller.load_state(settings.state_file)['capa_checkpoint'] == '2026-12-10T03:56:41Z'
