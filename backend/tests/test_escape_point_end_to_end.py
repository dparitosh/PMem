"""End to end: both escape points (change investigation and RCA agent) and the outcome JSON/PDF attached to Windchill.

Windchill and EIF are stand-ins (httpx.MockTransport); the RCA model is a fixed reply. Set EIF_LIVE_OLLAMA_TEST=1 to
also run the RCA against the Ollama configured in the root .env.local.
"""
import asyncio
import hashlib
import io
import json
import os
from pathlib import Path

import httpx
import pytest

from backend.agentic_service import escape_point, rca_agent
from backend.windchill_mcp import capa_reports, poller

pypdf = pytest.importorskip('pypdf')

CASE = 'CHG-INV-031'
INVESTIGATION = {'case_id': CASE, 'findings': {'occurrence_cause': ['QIF-117-001']},
                 'evidence': [{'id': 'QIF-117-001', 'title': 'Bearing seat diameter', 'lot': 'urn:lot:L-77', 'value': '30.021 mm',
                               'result': 'out of tolerance'},
                              {'id': 'QIF-117-002', 'title': 'Comparison lot', 'lot': 'urn:lot:L-76', 'value': '30.004 mm', 'result': 'pass'}]}
REVIEWED = 'Escape point: final inspection samples 1 in 20 and did not measure the seat diameter on lot L-77.'
RCA_EVIDENCE = {'record': {'kind': 'nonconformance', 'number': 'NC-0042', 'title': 'Bearing noise'}, 'gaps': [],
                'facts': [{'id': 'E1', 'source': 'Windchill', 'kind': 'record',
                           'text': 'NC-0042: bearing noise on IM-1500, lot L-77; seat diameter 30.021 mm, spec 30.000 +/-0.010.'},
                          {'id': 'E2', 'source': 'Windchill', 'kind': 'record', 'text': 'Comparison lot L-76 conforming: 30.004 mm.'},
                          {'id': 'E3', 'source': 'Windchill', 'kind': 'document',
                           'text': 'OP-020 rev B.1: wheel dress every 50 parts; final inspection samples 1 in 20 and does not measure the seat.'}]}


def _settings(tmp_path, **extra):
    env = {'WINDCHILL_MCP_ENABLED': 'true', 'WINDCHILL_MCP_URL': 'https://windchill.stand-in.test/mcp',
           'EIF_PLM_SOURCE_ID': 'windchill-prod', 'SPEED_EVENT_TOKEN': 'event-t', 'GRAPH_READ_TOKEN': 'read-t',
           'WINDCHILL_MCP_STATE_FILE': str(tmp_path / 'state.json'), 'WINDCHILL_MCP_DISCOVER_SINCE': '2026-12-01T00:00:00Z',
           'WINDCHILL_OUTBOX_DIR': str(tmp_path / 'outbox')}
    env.update(extra)
    return poller.Settings.from_env(env)


def _windchill(rows, calls):
    """A stand-in Windchill MCP server that records every tool call."""
    def handler(request):
        body = json.loads(request.content)
        if body.get('method') == 'initialize':
            return httpx.Response(200, json={'jsonrpc': '2.0', 'id': 1, 'result': {}}, headers={'mcp-session-id': 's'})
        if body.get('method') != 'tools/call':
            return httpx.Response(202)
        calls.append(body['params'])
        text = json.dumps({'value': rows}) if body['params']['name'] == 'wc_query' else 'ok'
        return httpx.Response(200, json={'jsonrpc': '2.0', 'id': body['id'], 'result': {'content': [{'type': 'text', 'text': text}]}})
    return httpx.MockTransport(handler)


def _pdf_text(content: bytes) -> str:
    return ''.join(''.join(p.extract_text() or '' for p in pypdf.PdfReader(io.BytesIO(content)).pages).split())


def _confirmed():
    proposal = escape_point.propose(INVESTIGATION)
    return proposal, escape_point.confirmation_record(CASE, REVIEWED, 'q.lead', proposal, 'reworded')


def test_investigation_escape_point_is_evidence_only_after_confirmation():
    proposal = escape_point.propose(INVESTIGATION)
    assert proposal['text'].startswith('Bearing seat diameter on lot L-77 (30.021 mm, out of tolerance) was not stopped')
    assert proposal['basis'] == ['QIF-117-001']
    assert escape_point.propose({'findings': {}, 'evidence': []})['text'] is None
    unconfirmed = escape_point.apply(INVESTIGATION, None)
    assert 'escape_point' not in unconfirmed['findings']
    assert not any(e['id'].startswith('EIF-ESCAPE') for e in unconfirmed['evidence'])
    for bad in ('short', 'x' * 1001):
        with pytest.raises(ValueError):
            escape_point.confirmation_record(CASE, bad, 'q.lead', proposal)
    _, confirmation = _confirmed()
    assert not confirmation['text'].lower().startswith('escape point') and confirmation['edited']
    confirmed = escape_point.apply(INVESTIGATION, confirmation)
    assert confirmed['findings']['escape_point'] == [f'EIF-ESCAPE-{CASE}']
    assert confirmed['evidence'][-1]['value'] == confirmation['text']


def test_confirmed_escape_point_reaches_one_capa_once(tmp_path):
    _, confirmation = _confirmed()
    settings = _settings(tmp_path, WINDCHILL_ESCAPE_WRITE_ENABLED='true')
    state = {'checkpoint': '', 'changes': {'00008': {'stage': 'awaiting_approval', 'case_id': CASE, 'parts': ['SHAFT-1500']}}}
    agentic = httpx.MockTransport(lambda r: httpx.Response(200, json={'escape_point': {'confirmation': confirmation}}))
    assert asyncio.run(poller.changes_with_new_escape_point(settings, state, agentic)) == ['00008']
    assert asyncio.run(poller.changes_with_new_escape_point(settings, state, agentic)) == []
    rows = [{'Number': '0000010008', 'ID': 'OR:CAPARequest:1', 'Description': 'Shaft overheating', 'AffectedObjects': [{'Number': 'SHAFT-1500'}]},
            {'Number': '0000010009', 'ID': 'OR:CAPARequest:2', 'Description': 'Old\nEscape point: already recorded',
             'AffectedObjects': [{'Number': 'SHAFT-1500'}]},
            {'Number': '0000000006', 'ID': 'OR:CAPARequest:3', 'AffectedObjects': [{'Number': 'HS-1'}]}]
    calls = []
    for _ in range(2):
        asyncio.run(poller.write_confirmed_escape_points(settings, state, ['00008'], {}, _windchill(rows, calls)))
    writes = [c for c in calls if c['name'] == 'wc_write_entity']
    assert len(writes) == 1 and 'CAPARequest:1' in writes[0]['arguments']['path']
    description = writes[0]['arguments']['body']['Description']
    assert description.startswith('Shaft overheating\nEscape point: final inspection') and 'confirmed by q.lead' in description
    assert _settings(tmp_path).escape_write_enabled is False


def test_outcome_json_and_pdf_carry_the_escape_point_and_attach_once(tmp_path):
    settings = _settings(tmp_path, WINDCHILL_ATTACH_ENABLED='true')
    state = {'checkpoint': '', 'changes': {'00008': {'stage': 'decision_started', 'tracking_id': 'plm-test', 'processing_change_id': 'p1'}}}
    decision = {'tracking_id': 'plm-test',
                'decision': {'run_id': 'goal-1', 'completed_at': '2026-12-11T10:00:00Z',
                             'result': {'disposition': 'recommend', 'summary': 'Correct the bearing seat grind',
                                        'recommendation': {'option_iri': 'urn:eif:option:OPT-B'}, 'rationale': 'Occurrence and escape point confirmed',
                                        'next_action': 'Release in Windchill', 'source_references': ['QIF-117-001', f'EIF-ESCAPE-{CASE}']}},
                'decision_case': {'change_request_number': 'CR-2026-000012', 'change_order_number': 'CO-2026-000009', 'source_issue_id': CASE,
                                  'affected_item': {'id': 'OR:wt.change2.WTChangeRequest2:340727', 'revision': 'v340726'}}}

    def eif(request):
        if request.url.path.endswith('/decision'):
            return httpx.Response(200, json=decision)
        return httpx.Response(200, json={'change_request': {'history': [{'action': 'accept', 'actor': 'reviewer', 'at': 't1'},
                                                                        {'action': 'authorize', 'actor': 'authorizer', 'at': 't2'}]}})
    asyncio.run(poller.advance(settings, state, transport=httpx.MockTransport(eif)))
    item, outbox = state['changes']['00008'], tmp_path / 'outbox'
    raw = (outbox / '00008-v340726.json').read_bytes()
    document = json.loads(raw)
    assert item['stage'] == 'outcome_written' and item['outcome_sha256'] == hashlib.sha256(raw).hexdigest()
    assert (outbox / '00008-v340726.json.sha256').read_text().startswith(item['outcome_sha256'])
    assert f'EIF-ESCAPE-{CASE}' in document['evidence'] and document['advisory_only'] is True
    assert [a['action'] for a in document['approvals']] == ['accept', 'authorize']
    text = _pdf_text((outbox / '00008-v340726.pdf').read_bytes())
    assert item['outcome_sha256'][:16] in text
    assert all(x in text for x in ('00008', 'CR-2026-000012', 'CO-2026-000009', f'EIF-ESCAPE-{CASE}'))
    assert not list(outbox.glob('*.part'))

    # Windchill's change, whose attachment list is filled in by each accepted attach call.
    row = {'Number': '00008', 'Attachments': []}

    class Calls(list):
        def append(self, params):
            if params['name'] == 'wc_attach_file':
                super().append(params)
                name = params['arguments']['file_name']
                row['Attachments'].append({'FileName': name, 'FileSize': (outbox / name).stat().st_size})
    calls = Calls()
    asyncio.run(poller.attach_outcome(settings, '00008', item, {}, transport=_windchill([row], calls)))
    assert item['stage'] == 'attached' and len(calls) == 2
    calls = Calls()
    asyncio.run(poller.attach_outcome(settings, '00008', item, {}, transport=_windchill([row], calls)))
    assert calls == []
    row['Attachments'].clear()

    changed = dict(item, stage='outcome_written', attached=[])
    (outbox / '00008-v340726.json').write_bytes(raw.replace(b'recommend', b'reject!!!'))
    asyncio.run(poller.attach_outcome(settings, '00008', changed, {}, transport=_windchill([row], calls)))
    assert changed['stage'] == 'needs_review' and calls == []


def _check_rca_escape_point(analysis):
    assert analysis['accepted'], analysis['problems'] or analysis['error']
    proposal = analysis['analysis']
    causes = {c['id']: c for c in proposal['causes']}
    escape = causes[proposal['escape_point']]
    assert escape['evidence_for'] and set(escape['evidence_for']) <= {'E1', 'E2', 'E3'} and escape['status'] != 'ruled out'
    with pytest.raises(ValueError):
        rca_agent.confirmation_record(analysis, 'q.lead', '', 'x', '', analysis['analysis_digest'])
    with pytest.raises(LookupError):
        rca_agent.confirmation_record(analysis, 'q.lead', 'Seat ground oversize on lot L-77.', 'Final inspection does not measure the seat.', '', 'stale')
    confirmation = rca_agent.confirmation_record(analysis, 'q.lead', 'Seat ground oversize on lot L-77.',
                                                 'Final inspection does not measure the seat diameter.', 'ok', analysis['analysis_digest'])
    name, pdf = capa_reports.rca_report('0000010008', dict(analysis, confirmation=confirmation), confirmation)
    text = _pdf_text(pdf)
    assert name.startswith('EIF-RCA-0000010008-') and name.endswith('.pdf')
    assert 'Finalinspectiondoesnotmeasuretheseatdiameter' in text and 'q.lead' in text


def test_rca_escape_point_confirmed_and_reported():
    reply = {'problem_statement': {'text': 'Bearing noise on IM-1500, lot L-77', 'evidence': ['E1']},
             'causes': [{'id': 'C1', 'category': 'machine', 'statement': 'Seat ground oversize on lot L-77', 'status': 'supported',
                         'why_chain': ['wheel worn'], 'evidence_for': ['E1', 'E2'], 'evidence_against': [], 'check': 'Dress log'},
                        {'id': 'C2', 'category': 'measurement', 'statement': 'Final inspection does not measure the seat', 'status': 'supported',
                         'why_chain': [], 'evidence_for': 'E3', 'evidence_against': [], 'check': 'Inspection plan'},
                        {'id': 'C3', 'category': 'people', 'statement': 'Operator skipped the wheel dress', 'status': 'possible',
                         'why_chain': [], 'evidence_for': [], 'evidence_against': [], 'check': 'Interview'}],
             'occurrence_cause': 'C1', 'escape_point': 'C2', 'gaps': []}

    async def chat(system, prompt):
        return json.dumps(reply), {'provider': 'test', 'name': 'fixed'}
    analysis = asyncio.run(rca_agent.analyze(RCA_EVIDENCE, chat))
    _check_rca_escape_point(analysis)
    assert [c['id'] for c in analysis['analysis']['causes']] == ['C1', 'C2']  # the uncited cause moved to the gaps
    assert analysis['analysis']['gaps'][0].startswith('Unconfirmed cause, no evidence cited (people)')


@pytest.mark.skipif(os.getenv('EIF_LIVE_OLLAMA_TEST') != '1', reason='set EIF_LIVE_OLLAMA_TEST=1 to call the configured Ollama')
def test_rca_escape_point_with_live_ollama(monkeypatch):
    from backend.agentic_service import bounded_llm
    root = Path(__file__).resolve().parents[2]
    for line in (root / '.env.local').read_text(encoding='utf-8').splitlines():
        if '=' in line and not line.lstrip().startswith('#'):
            key, value = line.split('=', 1)
            monkeypatch.setenv(key.strip(), value.strip())
    for _ in range(3):  # a small local model does not always name an escape point
        analysis = asyncio.run(rca_agent.analyze(RCA_EVIDENCE, lambda s, p: bounded_llm.llm_chat(s, p, 8000)))
        if analysis['accepted'] and analysis['analysis'].get('escape_point'):
            break
    _check_rca_escape_point(analysis)


def test_rca_escape_point_needs_a_check_record_not_a_result_or_change_text():
    facts = [{'id': 'E1', 'source': 'Windchill', 'kind': 'problem', 'text': 'Bearing overheating on lot 24-117.'},
             {'id': 'E2', 'source': 'Windchill', 'kind': 'change', 'text': 'Change 00008: seat machining and lot inspection.'},
             {'id': 'E3', 'source': 'QIF', 'kind': 'measurement', 'text': 'Comparison lot shaft-seat inspection: conforming.'},
             {'id': 'E4', 'source': 'QIF', 'kind': 'measurement', 'text': 'Shaft-seat inspection lot 24-117: out of tolerance.'}]
    evidence = {'record': {'kind': 'NC', 'number': 'NC-1', 'title': 'Overheating'}, 'facts': facts, 'gaps': []}
    reply = {'problem_statement': {'text': 'Bearing overheating on lot 24-117', 'evidence': ['E1']},
             'causes': [{'id': 'C1', 'category': 'Material/Method', 'statement': 'Seat ground oversize on lot 24-117', 'status': 'supported',
                         'evidence_for': ['E4']},
                        {'id': 'C2', 'category': 'measurement system', 'statement': 'Comparison lot inspection missed it', 'status': 'possible',
                         'evidence_for': ['E3']}],
             'occurrence_cause': 'C1', 'escape_point': 'C2', 'gaps': []}
    asked = []

    async def chat(system, prompt):
        asked.append(system)
        return json.dumps(reply), {}
    analysis = asyncio.run(rca_agent.analyze(evidence, chat))
    assert analysis['accepted']
    assert [c['category'] for c in analysis['analysis']['causes']] == ['material', 'measurement']
    assert analysis['analysis']['escape_point'] is None and len(asked) == 1  # no check record: no follow-up question
    assert analysis['analysis']['gaps'][0].startswith('Escape point not shown: no inspection plan, test or review record')
