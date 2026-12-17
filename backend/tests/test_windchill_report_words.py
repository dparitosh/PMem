"""The PDF reports speak to an engineer: recorded facts in words, no system text, and no approval a person did not give."""
import pytest

from backend.windchill_mcp import poller, report_words as w

FACTS = [{'id': 'E1', 'kind': 'related', 'source': '00001', 'text': 'Problem report 00001 on S: Heat (state Open). Seat wear is a supported causal hypothesis; confirm by controlled testing'},
         {'id': 'E2', 'kind': 'structure', 'source': 'A', 'text': 'A uses B, C.'},
         {'id': 'E3', 'kind': 'bom', 'source': 'A', 'text': 'A uses B, C.'}]
CAUSES = {'occurrence_cause': 'C1', 'causes': [
    {'id': 'C1', 'status': 'supported', 'statement': 'Seat wear is a supported causal hypothesis; confirm by controlled testing', 'evidence_for': ['E1'], 'check': '...'},
    {'id': 'C2', 'status': 'possible', 'statement': 'A uses B, C.', 'evidence_for': ['E2']}]}


def test_a_structure_line_is_not_listed_as_a_cause():
    causes, left = w.real_causes(CAUSES, FACTS)
    assert [c['id'] for c in causes] == ['C1'] and left == ['C2']
    without = {**CAUSES, 'causes': [{k: v for k, v in c.items() if k != 'evidence_for'} for c in CAUSES['causes']]}
    assert w.real_causes(without, FACTS)[1] == ['C2']   # the solution report holds the causes without their evidence


def test_facts_lose_system_fields_and_keep_their_values():
    part = {'kind': 'part', 'text': 'Part S Shaft: State Released; FolderLocation /x; EIF_BORE_DIAMETER 30.0; EIF_SOURCE_ID S-B'}
    assert w.fact(part) == 'Part S Shaft. State: Released. Bore diameter: 30.0 (unit not recorded).'
    assert w.fact({'kind': 'when', 'text': 'CreatedOn 2026-12-12'}) == 'Created on: 12 Dec 2026.'
    action = {'kind': 'action', 'text': 'Existing action A-1 (Corrective Action (Planned), state Proposal): . Effectiveness measure: none.'}
    assert w.fact(action) == 'Action A-1, corrective action (planned), status Proposal. It has no description. No effectiveness measure is recorded.'
    assert dict(w.facts_by_group(FACTS))['Parts, structure and process'] == [('E2, E3', 'A uses B, C.', 'A')]


@pytest.mark.parametrize('text', ['...', 'how the effect is measured', 'what is measured, how, and the limit it must meet', '', None])
def test_unfilled_agent_text_is_not_printed(text):
    assert w.proof(text) == ''


def test_approvals_say_whether_a_person_gave_them():
    def history(reason): return {'history': [{'action': 'accept', 'actor': 'Reviewer', 'at': '2026-12-14T11:52:21', 'reason': reason}]}
    automatic, person = poller._approvals(history(poller.AUTO_REASON)), poller._approvals(history('Checked the drawing'))
    assert 'approved automatically' in w.approval_statement(automatic) and 'No person reviewed' in w.approval_statement(automatic)
    assert w.approval_statement(person) == 'Each step was approved by a person: Reviewer.'
    old = [{'action': 'accept', 'by': 'Reviewer'}]   # results written before the reason was kept
    assert 'does not record whether' in w.approval_statement(old) and w.approval_way(old[0]) == 'Not recorded'


@pytest.mark.parametrize('text,said', [
    ('Disposition: needs evidence (0 of 6 checks met, see report) Linked CAPA 1: x', 'On hold: the evidence was not complete.'),
    ('Proposed by the EIF agent on 2026-12-12: O1, O2. Not yet selected by a reviewer. EIF recommended: O1.', 'Options O1 and O2 proposed by EIF on 12 Dec 2026. Not yet selected by a reviewer.'),
    ('Proposed by the EIF agent on 2026-12-16: O1. Assigned reviewer: Site, Administrator (Windchill owner); not yet selected. EIF recommended: O1.',
     'Option O1 proposed by EIF on 16 Dec 2026. Assigned reviewer Site, Administrator has not selected one yet.'),
    ('Occurrence cause: C1: Seat wear Escape point: not shown by the evidence', 'Probable cause: Seat wear. Why it was not caught: not known.'),
    ('No EIF decision recorded', 'No EIF result on this record.')])
def test_earlier_results_read_as_statements(text, said):
    assert w.earlier_result(text) == said


def test_assigned_reviewer_is_the_windchill_owner_until_a_person_approves():
    auto = [{'action': 'accept', 'by': 'svc', 'automatic': True}]
    line = w.assigned_reviewer('j.smith', auto)
    assert line.startswith('Assigned reviewer: j.smith, the owner of this change in Windchill.') and 'has not yet reviewed' in line
    assert w.assigned_reviewer('j.smith', [{'by': 'q.lead', 'automatic': False}]) is None   # a person approved
    assert w.assigned_reviewer('', auto) is None and w.assigned_reviewer(None, []) is None
