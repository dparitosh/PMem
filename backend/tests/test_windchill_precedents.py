"""Historical cases weighed by an investigation reach the decision summary and the Windchill attachment."""
from backend.agentic_service import goal_routes
from backend.windchill_mcp import outcome_pdf, poller


def _investigation():
    return {
        'change': 'CHG-INV-045', 'reason': 'Boss cracking at assembly.', 'engine_choice': 'OPT-B',
        'recorded_decision': {'option': 'OPT-B'},
        'options': [
            {'id': 'OPT-A', 'title': 'Glass-filled PC', 'passes': False, 'checks': [{}], 'validation': 'VAL-A',
             'historical': {'id': '8D-2023-044-OPT-A', 'title': 'Past option A', 'status': 'Not selected: new tool'}},
            {'id': 'OPT-B', 'title': 'Control resin drying', 'passes': True, 'checks': [{}, {}], 'validation': 'VAL-B',
             'historical': {'id': '8D-2023-044-OPT-B', 'title': 'Past option B', 'status': 'Selected in the historical case'}},
            {'id': 'OPT-C', 'title': 'New option', 'passes': False, 'checks': [{}], 'historical': None},
        ],
        'evidence': [{'id': 'INSP-1'}],
        'rules': {'rules': [{'rule': 'B06', 'outcome': 'PASS',
                             'explanation': '8D-2023-044 recalled; 2 past disposition(s) linked; every option is revalidated now.'}]},
    }


def test_precedents_list_each_past_case_with_the_current_check():
    precedents = goal_routes._investigation_precedents(_investigation())
    assert precedents['check'] == 'PASS'
    assert precedents['summary'].startswith('8D-2023-044 recalled')
    assert [c['past_record'] for c in precedents['cases']] == ['8D-2023-044-OPT-A', '8D-2023-044-OPT-B']
    assert precedents['cases'][1] == {'past_record': '8D-2023-044-OPT-B', 'title': 'Past option B',
                                      'past_disposition': 'Selected in the historical case', 'current_option': 'OPT-B',
                                      'current_check': 'meets every requirement'}


def test_no_precedents_when_no_past_case_is_linked():
    inv = _investigation()
    for option in inv['options']:
        option['historical'] = None
    assert goal_routes._investigation_precedents(inv) is None


def test_rationale_names_the_past_case_of_the_recommended_option():
    disposition, result, _ = goal_routes._investigation_result(_investigation())
    assert disposition == 'review_required'
    assert 'Past case 8D-2023-044-OPT-B: Selected in the historical case.' in result['rationale']
    assert len(result['rationale']) <= 320


def test_attachment_json_and_pdf_carry_the_precedents():
    precedents = goal_routes._investigation_precedents(_investigation())
    decision = {'decision': {'run_id': 'goal-1', 'completed_at': '2026-12-12T00:00:00Z',
                             'result': {'disposition': 'review_required', 'precedents': precedents,
                                        'decision_case': {'affected_item': {'id': 'OR:1', 'revision': 'v1'}}}}}
    document = poller.outcome_document('10020', decision, [])
    assert document['precedents']['cases'][0]['past_record'] == '8D-2023-044-OPT-A'
    content = outcome_pdf.blocks(document, 'abc')
    assert ('section', '5  Historical precedents and lessons learned') in content
    table = next(b for b in content if b[0] == 'table' and b[1][0] == 'Past record')
    assert table[2][1] == ('8D-2023-044-OPT-B', 'Selected in the historical case', 'OPT-B: meets every requirement')
    assert outcome_pdf.render(document, 'abc').startswith(b'%PDF')


def test_attachment_says_when_no_past_case_was_linked():
    document = poller.outcome_document('10021', {'decision': {'result': {}}}, [])
    assert document['precedents'] is None
    assert ('para', 'No past case was linked to this assessment.') in outcome_pdf.blocks(document, 'abc')


def test_attachment_lists_approved_lessons_on_the_parts():
    lessons = [{'part': 'HOUS-1500', 'lesson': 'Check resin drying logs before torque changes.', 'source': 'CR:10010',
                'approved_by': 'quality.lead', 'approved_at': '2026-12-01'}]
    document = poller.outcome_document('10022', {'decision': {'result': {}}}, [], lessons)
    assert document['lessons'] == lessons
    table = next(b for b in outcome_pdf.blocks(document, 'abc') if b[0] == 'table' and b[1][0] == 'Part')
    assert table[2] == [('HOUS-1500', 'Check resin drying logs before torque changes.', 'CR:10010 (quality.lead)')]


def test_attachment_says_when_no_lesson_is_approved():
    document = poller.outcome_document('10023', {'decision': {'result': {}}}, [])
    table = next(b for b in outcome_pdf.blocks(document, 'abc') if b[0] == 'table' and b[1][0] == 'Part')
    assert table[2] == [('-', 'No approved lesson on these parts yet.', '')]


def test_lessons_for_parts_is_empty_when_the_store_cannot_be_read(monkeypatch):
    from backend.agentic_service import change_workspace, summary_agent
    monkeypatch.setattr(summary_agent, 'Store', lambda: (_ for _ in ()).throw(RuntimeError('no database')))
    assert change_workspace.lessons_for_parts(['HOUS-1500']) == []
