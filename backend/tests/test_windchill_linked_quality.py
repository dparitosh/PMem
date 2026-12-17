"""A change uses the CAPA linked to it and the past records on its parts, without turning a recommendation into evidence."""
import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from backend.windchill_mcp import attribute_sync, linked_quality as lq, outcome_pdf, poller

PARTS = [{'Number': 'SHAFT-1', 'Name': 'Shaft'}]
CHANGE = {'Number': '10019', 'Name': 'Recalibrate', 'CreatedBy': 'j.smith', 'AffectedObjects': PARTS, 'ReferenceObjects': [
    {'ID': 'OR:com.ptc.qualitymanagement.capa.request.CAPAChangeRequest:1', 'Number': '0000010017', 'Name': 'Micro slip'},
    {'ID': 'OR:wt.doc.WTDocument:2', 'Number': 'DOC-1', 'Name': 'Other'}]}
OTHERS = [CHANGE,
          {'Number': '10018', 'Name': 'Recalibrate', 'AffectedObjects': PARTS, 'EIF_SOURCE_ID': 'EIF-IMPACT:CR-1', 'EIF_IMPACT_SUMMARY': 'Disposition: needs_evidence\nRationale: none.'},
          {'Number': '10001', 'Name': 'Elsewhere', 'AffectedObjects': [{'Number': 'HOUS-1'}]}]
CAPAS = [{'Number': '0000010017', 'Name': 'Micro slip', 'AffectedObjects': PARTS},
         {'Number': '0000010013', 'Name': 'Typed by hand', 'AffectedObjects': PARTS, 'EIF_SOURCE_ID': 'EIF-RCA:1', 'EIF_RECOMM_OPTION': 'PLAN DON'}]
RCA = {'accepted': True, 'analysis': {'occurrence_cause': 'C1', 'escape_point': None, 'causes': [{'id': 'C1', 'status': 'supported', 'statement': 'Oversize seat'}]}}
SOLUTION = {'accepted': True, 'solution': {'recommendation': {'options': ['O1'], 'rationale': 'It stops the slip.'}, 'options': [
    {'id': 'O1', 'action_type': 'containment', 'title': 'Containment: Rework shafts', 'parts': ['SHAFT-1'], 'verification': 'required: measure the fit'},
    {'id': 'O2', 'action_type': 'preventive', 'title': 'Not chosen', 'parts': []}]}}


def outcome(**more):
    return {'contract': 'x', 'windchill': {'change_number': '10019', 'iteration': 'v1'}, 'eif': {'change_request_number': 'CR-34', 'change_order_number': 'CO-27'},
            'decision': {'disposition': 'needs_evidence', 'summary': 'Hold.', 'rationale': 'No verification evidence was linked to this case.', 'next_action': 'Link.', 'recommendation': None},
            'evidence': {}, 'findings': [], 'options': [], 'precedents': None, 'lessons': [], 'approvals': [], **more}


def collect(rca=RCA, solution=SOLUTION, change=CHANGE):
    async def read(tool, args):
        if args.get('filter'):
            return [change]
        return CAPAS if args['entity_set'] == 'CAPAs' else OTHERS

    async def stored(path): return rca if path.startswith('rca/') else solution
    return asyncio.run(lq.collect('10019', read, stored))


def test_linked_capa_and_history_are_read():
    found = collect()
    capa, = found['capas']
    assert found['change']['owner'] == 'j.smith'   # the change's Windchill owner, its assigned reviewer
    assert capa['number'] == '0000010017' and capa['cause'] == 'Oversize seat' and [o['id'] for o in capa['options']] == ['O1']
    assert capa['options'][0]['verification'] == 'measure the fit' and capa['reviewed_by'] is None
    assert [(h['number'], h['same_title'], h['decision']) for h in found['history']] == [
        ('10018', True, 'Disposition: needs evidence Rationale: none.'), ('0000010013', False, lq.NO_DECISION)]   # hand-typed text is not EIF's


def test_the_reason_names_the_capa_and_what_is_missing_but_the_disposition_stays():
    document = lq.apply(outcome(), collect())
    decision = document['decision']
    assert decision['disposition'] == 'needs_evidence' and decision['checked_reason'].startswith('No verification evidence')
    assert 'CAPA 0000010017 is linked' in decision['rationale'] and 'to be confirmed by testing' in decision['rationale']
    assert decision['recommendation'] == 'From CAPA 0000010017: O1 Rework shafts'
    assert 'escape point' in decision['next_action'] and 'verification results for O1' in decision['next_action']
    item = {'stage': 'attached'}
    text = attribute_sync.impact_attributes('10019', item, document)['EIF_IMPACT_SUMMARY']
    assert 'Linked CAPA 0000010017' in text and 'O1' in text and len(text.encode()) <= 500


def test_a_decision_on_a_checked_case_and_a_change_without_capa_stay_as_they_are():
    checked = outcome(options=[{'option': 'OPT-B', 'coverage': 'requirements_met'}])
    assert lq.apply(checked, collect())['decision'] == checked['decision']
    alone = lq.apply(outcome(), {'capas': [], 'history': []})
    assert alone['decision'] == outcome()['decision']
    assert 'Rationale: No verification' in attribute_sync.impact_attributes('10019', {'stage': 'attached'}, alone)['EIF_IMPACT_SUMMARY']


def test_a_linked_capa_without_results_says_so():
    document = lq.apply(outcome(), collect(rca=None, solution=None))
    assert 'no accepted root cause' in document['decision']['rationale'] and 'a selected solution option' in document['decision']['next_action']
    assert 'no accepted root cause' in '\n'.join(lq.summary_lines(document))


def test_the_report_shows_capa_options_and_past_decisions():
    pytest.importorskip('matplotlib')
    document = lq.apply(outcome(), collect())
    text = json.dumps(outcome_pdf.blocks(document, 'a'))
    for expected in ('Oversize seat', 'The cause is an EIF proposal', 'Rework shafts', 'Change 10018', 'has the same title'):
        assert expected in text
    assert 'No earlier record was linked' not in text and outcome_pdf.render(document, 'a' * 64).startswith(b'%PDF')


def test_unreadable_links_are_tried_again_then_reported(monkeypatch):
    async def fail(*_args): raise httpx.ConnectError('down')
    monkeypatch.setattr(lq, 'collect', fail)
    item, settings = {}, SimpleNamespace(mcp_url='m', agentic_base='http://x', read_token='t')
    tries = [asyncio.run(poller.linked_records(settings, None, '10019', item, {})) for _ in range(3)]
    assert tries == [None, None, {'capas': [], 'history': [], 'unread': True}] and item == {}
    assert 'could not be read from Windchill' in json.dumps(outcome_pdf.blocks(lq.apply(outcome(), tries[2]), 'a'))


def test_the_disposition_analysis_explains_the_decision_without_changing_it():
    from backend.windchill_mcp import disposition
    document = lq.apply(outcome(), collect())
    document['disposition_analysis'] = a = disposition.analyse(document)
    results = {c['check']: c['result'] for c in a['checks']}
    assert results['Occurrence cause'] == 'partly met' and results['Escape point (why it was not caught)'] == 'not met'
    assert results['Not a repeat of an earlier change'] == 'not met' and a['met'] == 0
    assert [(x['disposition'], x['given']) for x in a['alternatives']] == [('needs evidence', True), ('review required', False)]
    assert a['options'][0]['result'] == 'Decide in the CAPA' and document['decision']['disposition'] == 'needs_evidence'
    text = attribute_sync.impact_attributes('10019', {'stage': 'attached'}, document)['EIF_IMPACT_SUMMARY']
    assert text.startswith('Disposition: needs evidence (0 of 6 checks met, see report)') and len(text.encode()) <= 500
    shown = json.dumps(outcome_pdf.blocks(document, 'a'))
    assert 'Is the cause proven?' in shown and 'checks met' not in shown and 'Not on hold: the CAPA team decides' in shown


def test_the_analysis_of_a_checked_case_names_the_preferred_and_failing_options():
    from backend.windchill_mcp import disposition
    document = outcome(options=[{'option': 'OPT-A', 'coverage': 'requirements_not_met'}, {'option': 'OPT-B', 'coverage': 'requirements_met'}])
    document['decision'].update(disposition='review_required', recommendation={'preferred_option_iris': ['OPT-B']})
    a = disposition.analyse(document)
    assert [o['result'] for o in a['options']] == ['Not suitable', 'Preferred, for engineering review']
    assert [x['given'] for x in a['alternatives']] == [False, True]
    assert {c['check']: c['result'] for c in a['checks']}['Occurrence cause and escape point'] == 'not met'
    assert disposition.analyse({}) is None


def test_results_written_before_the_analysis_keep_their_report_and_summary():
    old = outcome()
    assert 'were not kept with this result' in json.dumps(outcome_pdf.blocks(old, 'a'))
    assert attribute_sync.impact_attributes('1', {'stage': 'attached'}, old)['EIF_IMPACT_SUMMARY'].startswith('Disposition: needs_evidence\n')


@pytest.mark.parametrize('field,text', [('EIF_RECOMM_OPTION', 'Proposed by the EIF agent on 2026-12-13: O1. Not yet selected by a reviewer.'),
                                        ('EIF_RCA', 'Drafted by the EIF agent on 2026-12-13. Not yet confirmed by a reviewer.\nOccurrence cause: C1'),
                                        ('EIF_RCA', 'Confirmed by q.lead on 2026-12-13.\nOccurrence cause: C1')])
def test_results_in_the_current_wording_stay_in_the_history(field, text):
    assert lq._decision({'EIF_SOURCE_ID': 'EIF-RCA:1', field: text}, 'CAPA') == ' '.join(text.splitlines())
