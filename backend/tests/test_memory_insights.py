"""Insights are counted from retained agent results; nothing is inferred."""
from backend.agentic_service import memory_insights


def analysis(number, parts, causes, accepted=True, confirmation=None):
    return {'record': {'number': number, 'title': f'Record {number}', 'state': 'Plan', 'parts': parts}, 'accepted': accepted,
            'confirmation': confirmation, 'created_at': f'2026-12-1{number}T00:00:00Z',
            'analysis': {'problem_statement': {'text': 'Fit loss'}, 'causes': causes, 'gaps': ['No test evidence.']}}


SUPPORTED = {'id': 'C1', 'statement': 'Batch variation', 'category': 'material', 'status': 'supported', 'evidence_for': ['E1', 'E2']}
POSSIBLE = {'id': 'C2', 'statement': 'Tool wear', 'category': 'machine', 'status': 'possible'}


def test_patterns_across_records_and_supported_causes_first():
    result = memory_insights.build({'CAPA:1': analysis('1', ['SHAFT'], [POSSIBLE, SUPPORTED]), 'NC:2': analysis('2', ['SHAFT', 'BEARING'], [SUPPORTED])}, {}, {}, {})
    assert [row['number'] for row in result['records']] == ['2', '1']
    assert [cause['id'] for cause in result['records'][1]['causes']] == ['C1', 'C2']
    assert result['cause_categories'][0] == {'category': 'material', 'total': 2, 'supported': 2, 'possible': 0, 'ruled_out': 0}
    assert result['recurring_parts'] == [{'part': 'SHAFT', 'records': ['CAPA 1', 'NC 2']}]
    assert result['totals']['confirmed_causes'] == 0


def test_rejected_results_are_never_shown_as_findings():
    solution = {'accepted': False, 'record': {'title': 'Fit'}, 'solution': {'options': [{'id': 'O1', 'title': 'Rework'}]}}
    result = memory_insights.build({'CAPA:1': analysis('1', [], [SUPPORTED], accepted=False)}, {'1': solution}, {}, {})
    row = result['records'][0]
    assert row['causes'] == [] and row['actions'] == [] and row['solution_rejected'] is True
    assert result['totals']['causes'] == 0


def test_actions_lessons_and_report_approval():
    solution = {'accepted': True, 'record': {}, 'solution': {'options': [{'id': 'O1', 'title': 'Recalibrate', 'action_type': 'corrective'}, {'id': 'O2', 'title': 'Train'}],
                                                             'recommendation': {'options': ['O1']}}}
    lesson = {'source': 'CAPA 1', 'lesson': 'Check the fit per batch', 'approved_by': 'Reviewer', 'approved_at': '2026-12-12'}
    result = memory_insights.build({'CAPA:1': analysis('1', ['SHAFT'], [SUPPORTED], confirmation={'occurrence_cause': 'Batch'})}, {'1': solution},
                                   {'CAPA:1': {'accepted': True, 'approval': None}, 'CAPA:9': {'accepted': False, 'record': {}}},
                                   {'SHAFT': {'items': [lesson]}, 'BEARING': {'items': [lesson]}})
    row = next(item for item in result['records'] if item['number'] == '1')
    assert [item['recommended'] for item in row['actions']] == [True, False]
    assert row['report'] == 'awaiting approval' and row['cause_confirmed'] is True
    assert result['lessons'][0]['parts'] == ['SHAFT', 'BEARING'] and result['totals']['approved_lessons'] == 1
    assert next(item for item in result['records'] if item['number'] == '9')['report'] == 'not accepted'


def test_empty_memory():
    result = memory_insights.build({}, {}, {}, {})
    assert result['records'] == [] and set(result['totals'].values()) == {0}


def test_unnamed_model_elements_show_their_type_not_the_tool_identifier():
    import json
    from backend.graph_service.computation import _readable_names
    kind = json.dumps({'https://example.org/ceim/modelType': [{'value': 'uml:CallBehaviorAction'}]})
    nodes = [{'name': '_A5jcUgPvEe2rVIud6CQ35Q', 'source_properties': kind}, {'name': '_19_0_2_4520142_1657362849654', 'source_properties': None},
             {'name': '_Pump housing', 'source_properties': kind}, {'name': 'Evaporator', 'source_properties': None}]
    _readable_names(nodes)
    assert [row['name'] for row in nodes] == ['Unnamed call behavior action', 'Unnamed record', '_Pump housing', 'Evaporator']
    assert all('source_properties' not in row for row in nodes)
