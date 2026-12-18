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


class History:
    """Recorded state changes of CAPA-IM-0001 and the average stay of all CAPAs."""
    def __init__(self, fail=False):
        self.fail = fail

    def entity_history(self, iri):
        from datetime import datetime, timezone
        if self.fail:
            raise OSError('history tables missing')
        assert iri == 'urn:pmem:windchill:capa:CAPA-IM-0001'
        at = lambda d, h: datetime(2026, 12, d, h, tzinfo=timezone.utc)  # noqa: E731
        status = 'urn:pmem:windchill:status'
        return {'value_changes': [
            {'property_iri': status, 'changed_at': at(10, 8), 'from_value': None, 'to_value': 'Investigation'},
            {'property_iri': status, 'changed_at': at(12, 8), 'from_value': 'Investigation', 'to_value': 'Closure'}]}

    def time_in_value(self, class_iri, prop):
        assert class_iri == 'urn:pmem:windchill:CAPA'
        return [{'value': 'Investigation', 'average_hours': 20.0}]


def test_learning_report_cites_state_history_against_the_class_average():
    ev = asyncio.run(sm.collect('CAPA', 'CAPA-IM-0001', read, state={'changes': {}}, stores=(RcaStore(), SolStore()), history=History()))
    found = [f for f in ev['facts'] if f['kind'] == 'history']
    assert [f['text'] for f in found] == [
        'status set to Investigation on 2026-12-10 08:00.',
        'status changed from Investigation to Closure on 2026-12-12 08:00 after 48.0 h in Investigation (all records average 20.0 h in Investigation).']
    assert all(f['source'] == 'EIF history CAPA-IM-0001' for f in found)


def test_learning_report_without_history_tables_still_collects():
    ev = asyncio.run(sm.collect('CAPA', 'CAPA-IM-0001', read, state={'changes': {}}, stores=(RcaStore(), SolStore()), history=History(fail=True)))
    assert ev['facts'] and not any(f['kind'] == 'history' for f in ev['facts'])


def test_a_record_without_parts_is_accepted_without_lessons():
    block = {'text': 'Done.', 'evidence': ['E1']}
    report = {'summary': block, 'sections': [{'heading': h, **block} for h in ('Problem', 'Actions taken', 'Related changes')],
              'outcome': {'value': 'effective', **block}, 'lessons': [{'lesson': 'Check the seat early.', 'parts': [], 'evidence': ['E1']}], 'gaps': []}
    assert sm.gate(report, 'CAPA', {'E1'}, set()) == []
    assert report['lessons'] == [] and report['gaps'] == [sm.NO_PARTS]


def test_a_section_the_evidence_does_not_cover_may_say_not_shown():
    block = {'text': 'Done.', 'evidence': ['E1']}
    report = {'summary': block, 'sections': [{'heading': 'Problem', **block}, {'heading': 'Root cause', 'text': 'Not shown', 'evidence': []},
                                             {'heading': 'Actions taken', **block}],
              'outcome': {'value': 'not shown', 'text': 'Not shown', 'evidence': ['E1']}, 'lessons': [], 'gaps': []}
    assert sm.gate(report, 'CAPA', {'E1'}, {'SHAFT-1500'}) == []
    assert report['gaps'] == ['Root cause: not shown in the evidence.']
    report['sections'][1]['text'] = 'The grinder drifted.'   # a claim still needs evidence
    assert sm.gate(report, 'CAPA', {'E1'}, {'SHAFT-1500'}) == ['Section Root cause: write it and cite evidence.']


def test_an_empty_placeholder_lesson_is_dropped_not_rejected():
    block = {'text': 'Done.', 'evidence': ['E1']}
    report = {'summary': block, 'sections': [{'heading': h, **block} for h in ('Problem', 'Actions taken', 'Related changes')],
              'outcome': {'value': 'effective', **block}, 'lessons': [{'lesson': '', 'parts': [], 'evidence': []}], 'gaps': []}
    assert sm.gate(report, 'CAPA', {'E1'}, {'SHAFT-1500'}) == [] and report['lessons'] == []


def test_an_outcome_of_not_shown_needs_no_citation():
    block = {'text': 'Done.', 'evidence': ['E1']}
    report = {'summary': block, 'sections': [{'heading': h, **block} for h in ('Problem', 'Actions taken', 'Related changes')],
              'outcome': {'value': 'not shown', 'text': 'Not shown', 'evidence': []}, 'lessons': [], 'gaps': []}
    assert sm.gate(report, 'CAPA', {'E1'}, {'SHAFT-1500'}) == []
    report['outcome']['value'] = 'effective'   # a stated outcome still needs evidence
    assert sm.gate(report, 'CAPA', {'E1'}, {'SHAFT-1500'}) == ['Outcome: write it and cite evidence.']


def test_a_rejected_rerun_keeps_the_accepted_report():
    from backend.agentic_service import rca_agent
    accepted = {'record': {'kind': 'CAPA', 'number': '1'}, 'accepted': True, 'report': {'outcome': {'value': 'effective'}}}
    rerun = {'record': {'kind': 'CAPA', 'number': '1'}, 'accepted': False, 'report': None, 'created_at': 't',
             'problems': [], 'error': 'The language model is unavailable (HTTPStatusError).'}
    kept = rca_agent.to_store(rerun, accepted)
    assert kept['accepted'] and kept['report'] == accepted['report'] and kept['last_attempt']['error'].startswith('The language')
