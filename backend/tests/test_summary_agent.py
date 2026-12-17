"""Learning agent: change and CAPA summary reports, gate, approval and lessons fed back as evidence."""
import asyncio
import json

import pytest

from backend.agentic_service import summary_agent as sm


class Reg:
    def __init__(self, data=None):
        self.data = dict(data or {})

    def get(self, k):
        return self.data.get(k)

    def put(self, k, v):
        self.data[k] = v


class RcaStore:
    def get(self, kind, number):
        if number == 'CAPA-IM-0001':
            return {'accepted': True, 'analysis': {'causes': [{'id': 'C1', 'statement': 'Seat ground oversize'}], 'occurrence_cause': 'C1', 'escape_point': None},
                    'confirmation': {'confirmed_by': 'q.lead', 'occurrence_cause': 'Seat ground oversize at OP-020', 'escape_point': 'No seat check'}}
        return None


class SolStore:
    def get(self, number):
        if number == 'CAPA-IM-0001':
            return {'accepted': True, 'selection': {'options': ['O1']}, 'solution': {'options': [
                {'id': 'O1', 'action_type': 'corrective', 'title': 'Recalibrate OP-020', 'verification': 'Cpk'},
                {'id': 'O2', 'action_type': 'preventive', 'title': 'Not chosen', 'verification': ''}]}}
        return None


AFFECTED = [{'Number': 'SHAFT-1500'}]


async def read(tool, args):
    es = args['entity_set']
    if es == 'CAPAs' and 'filter' in args:
        return [{'Number': 'CAPA-IM-0001', 'Name': 'Micro slip', 'State': {'Display': 'Closure'}, 'AffectedObjects': AFFECTED,
                 'Plan': {'Number': '00003', 'Name': 'Plan', 'State': 'Completed', 'Actions': [{'ActionID': 'A1', 'ActionType': 'Corrective', 'Description': 'Recalibrate grinder', 'EffectivenessMeasure': 'Cpk > 1.33', 'EffectivenessRequired': True}]}}]
    if es == 'ChangeRequests' and 'filter' in args:
        return [{'Number': 'CR-IM-0001', 'Name': 'Grind change', 'State': {'Display': 'Resolved'}, 'AffectedObjects': AFFECTED}]
    if es == 'ChangeRequests':
        return [{'Number': 'CR-IM-0001', 'Name': 'Grind change', 'State': 'Resolved', 'AffectedObjects': AFFECTED}]
    if es == 'CAPAs':
        return [{'Number': 'CAPA-IM-0001', 'Name': 'Micro slip', 'State': 'Closure', 'AffectedObjects': AFFECTED}]
    if es == 'Nonconformances':
        return [{'Number': 'NC-IM-0001', 'Name': 'Overheating', 'State': 'Closed', 'AffectedObjects': AFFECTED}]
    return []


def test_capa_summary_collects_actions_rca_and_selected_options_only():
    ev = asyncio.run(sm.collect('CAPA', 'CAPA-IM-0001', read, state={'changes': {}}, stores=(RcaStore(), SolStore())))
    text = ' '.join(f['text'] for f in ev['facts'])
    assert 'Effectiveness measure: Cpk > 1.33' in text and 'Confirmed by q.lead' in text
    assert 'Selected option O1' in text and 'Not chosen' not in text
    assert 'NC-IM-0001' in text and 'Change CR-IM-0001' in text


def test_change_summary_reads_the_eif_impact_outcome(tmp_path, monkeypatch):
    (tmp_path / 'CR-IM-0001-v1.json').write_text(json.dumps({'decision': {'disposition': 'approve', 'rationale': 'Fit restored', 'next_action': 'Release'},
                                                             'approvals': [{'action': 'accept', 'by': 'ccb'}], 'eif': {'change_request_number': 'CR-2026-1'}}))
    monkeypatch.setenv('WINDCHILL_OUTBOX_DIR', str(tmp_path))
    state = {'changes': {'CR-IM-0001': {'stage': 'outcome_written', 'outcome_file': 'CR-IM-0001-v1.json', 'eif_change_request': 'CR-2026-1'}}}
    ev = asyncio.run(sm.collect('CR', 'CR-IM-0001', read, state=state, stores=(RcaStore(), SolStore())))
    text = ' '.join(f['text'] for f in ev['facts'])
    assert 'Impact decision: approve' in text and 'accept by ccb' in text and 'CAPA CAPA-IM-0001' in text


EV = {'record': {'kind': 'CAPA', 'number': 'CAPA-IM-0001', 'parts': ['SHAFT-1500']},
      'facts': [{'id': f'E{i}', 'source': 's', 'kind': 'k', 'text': 't'} for i in range(1, 4)], 'gaps': []}
GOOD = {'summary': {'text': 'Closed after grinder recalibration', 'evidence': ['E1']},
        'sections': [{'heading': h, 'text': 'Text here', 'evidence': ['E2']} for h in ('Problem', 'Root cause', 'Actions taken')],
        'outcome': {'value': 'effective', 'text': 'Cpk met', 'evidence': ['E3']},
        'lessons': [{'lesson': 'Check seat diameter before rotor assembly', 'parts': ['SHAFT-1500'], 'evidence': ['E2']}]}


def test_draft_approval_and_lessons_feed_later_runs():
    async def chat(s, p):
        assert 'CAPA summary report' in s
        return json.dumps(GOOD), {'provider': 'test'}
    out = asyncio.run(sm.draft(EV, chat))
    assert out['accepted'] and out['report']['outcome']['value'] == 'effective'
    approval = sm.approval_record(out, 'q.lead', [1], '', out['report_digest'])
    store = sm.Store.__new__(sm.Store)
    store.reports, store.lessons = Reg(), Reg()
    store.keep_lessons({**out, 'approval': approval})
    later = sm.add_lessons({'record': {'parts': ['SHAFT-1500']}, 'facts': [{'id': 'E1', 'source': 'x', 'kind': 'k', 'text': 't'}]}, store)
    assert later['facts'][-1]['id'] == 'E2' and 'Check seat diameter' in later['facts'][-1]['text']
    with pytest.raises(ValueError):
        sm.approval_record(out, 'q.lead', [2], '', None)


def test_gate_rejects_uncited_unknown_parts_and_bad_outcome():
    bad = {**GOOD, 'outcome': {'value': 'great', 'text': 'x', 'evidence': ['E9']},
           'lessons': [{'lesson': 'Housing matters a lot', 'parts': ['HOUS-1500'], 'evidence': ['E1']}]}

    async def chat(s, p):
        return json.dumps(bad), {}
    out = asyncio.run(sm.draft(EV, chat))
    text = ' '.join(out['problems'])
    assert not out['accepted'] and 'Outcome value' in text and 'E9' in text and 'HOUS-1500' not in sm.KINDS and 'parts must be from' in text


def test_lesson_parts_are_matched_to_the_record_part_numbers():
    from backend.agentic_service import summary_agent as s
    parts = {'ASM-ROT-1500', 'SHAFT-1500'}
    assert s.match_parts(['SHAFT-1500 Rotor Shaft', 'asm-rot-1500'], parts) == ['SHAFT-1500', 'ASM-ROT-1500']
    assert s.match_parts([], parts) == ['ASM-ROT-1500', 'SHAFT-1500']           # no part named: the record's parts
    assert s.match_parts(['HOUS-1'], parts) == ['HOUS-1']                         # another part stays, the gate rejects it
    assert s.match_parts(['SHAFT-15000'], parts) == ['SHAFT-15000']               # a longer number is not a match


def test_an_unaccepted_learning_report_is_retried_not_done():
    import asyncio, httpx
    from types import SimpleNamespace
    from backend.windchill_mcp import orchestrator
    body = {'accepted': False, 'problems': ['Give at least three sections.']}
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=body))
    settings = SimpleNamespace(read_token='t', agentic_base='http://agentic.example')
    status, detail = asyncio.run(orchestrator._summary_runner('CAPA')('1', settings, {}, transport))
    assert status == 'failed' and detail.startswith('No accepted report: Give at least three sections.')


def test_short_report_is_sent_back_with_the_missing_section_names(monkeypatch):
    monkeypatch.setenv('SUMMARY_LLM_RETRIES', '2')
    short = {**GOOD, 'sections': GOOD['sections'][:1]}
    prompts = []

    async def chat(s, p):
        prompts.append(json.loads(p))
        return json.dumps(short if len(prompts) < 3 else GOOD), {}
    out = asyncio.run(sm.draft(EV, chat))
    assert out['accepted'] and len(prompts) == 3   # first answer, then two retries
    reason = ' '.join(prompts[1]['rejected_because'])
    assert 'Add these' in reason and 'Actions taken' in reason and 'Effectiveness' in reason


def test_retries_are_bounded(monkeypatch):
    monkeypatch.setenv('SUMMARY_LLM_RETRIES', '9')
    assert sm.retries() == 5
    monkeypatch.setenv('SUMMARY_LLM_RETRIES', 'x')
    assert sm.retries() == 2
