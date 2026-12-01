import copy
import pytest
from backend.agentic_service.decision_comparison import evaluate
QUESTION='Require temperature <=80 degC, speed >=1500 rpm and lead time <=10 days. Choose the lowest incremental-cost feasible option.'
def fixture():
 return {'comparison_rows':[{'option_record_id':name,'option':name,'option_values':{'externalId':name,'estimatedIncrementalCost':cost,'cost_unit':'USD/unit','leadTime':days,'leadTime_unit':'day'},'evaluations':[{'record_id':'test-'+name,'values':{'externalId':'TEST-'+name,'temperature':temp,'temperature_unit':'degC','speed':speed,'speed_unit':'rpm'}}]} for name,cost,days,temp,speed in [('A',3,5,85,1500),('B',8,5,76,1500),('C',2,1,78,1300)]]}
def test_evaluates_actual_measurements_and_cost_without_hardcoded_winner():
 source=fixture();result=evaluate(QUESTION,source)
 assert result['comparison']['preferred_record_ids']==['B']
 assert 'TEST-B' in result['business_summary']
 source['comparison_rows'][0]['evaluations'][0]['values']['temperature']=75
 assert evaluate(QUESTION,source)['comparison']['preferred_record_ids']==['A']
 assert evaluate(QUESTION.replace('<=80','<=90'),fixture())['comparison']['preferred_record_ids']==['A']
@pytest.mark.parametrize('value',[None,'NaN',True,'not measured'])
def test_missing_or_invalid_potentially_feasible_measurement_holds(value):
 source=fixture();source['comparison_rows'][1]['evaluations'][0]['values']['temperature']=value
 with pytest.raises(ValueError):evaluate(QUESTION,source)
def test_unit_mismatch_and_conflicting_test_results_hold():
 source=fixture();source['comparison_rows'][1]['evaluations'][0]['values']['temperature_unit']='degF'
 with pytest.raises(ValueError):evaluate(QUESTION,source)
 source=fixture();test=copy.deepcopy(source['comparison_rows'][1]['evaluations'][0]);test['values']['temperature']=90;source['comparison_rows'][1]['evaluations'].append(test)
 with pytest.raises(ValueError):evaluate(QUESTION,source)
def test_unknown_criteria_and_missing_objective_hold():
 with pytest.raises(ValueError):evaluate(QUESTION.replace('temperature','pressure'),fixture())
 with pytest.raises(ValueError):evaluate(QUESTION.replace('lowest incremental-cost','preferred'),fixture())
def test_comparison_does_not_mutate_source_or_grant_approval():
 source=fixture();before=copy.deepcopy(source);result=evaluate(QUESTION,source)
 assert source==before
 assert result['comparison']['advisory_only'] is True
 assert 'approved' not in result['business_summary'].lower()


def test_linked_requirement_uses_paired_measurements_in_the_same_configuration():
    source = fixture()
    source['comparison_requirements'] = [{
        'record_id': 'req-node',
        'values': {'name': 'Interference fit', 'externalId': 'REQ-1', 'configurationId': 'baseline-A',
                   'comparisonCalculation': 'difference', 'minuendProperty': 'shaftDiameter',
                   'subtrahendProperty': 'boreDiameter', 'lowerLimit': '20', 'upperLimit': '40',
                   'unit': 'um'},
    }]
    for row, shaft in zip(source['comparison_rows'], ('50.005', '50.030', '50.050')):
        row['evaluations'][0]['values'].update(configurationId='baseline-A', shaftDiameter=shaft,
                                              shaftDiameter_unit='mm', boreDiameter='50000',
                                              boreDiameter_unit='um')
    prompt = 'Choose the lowest cost.'
    result = evaluate(prompt, source)['comparison']
    assert result['preferred_record_ids'] == ['B']
    assert [row['checks'][0]['status'] for row in result['alternatives']] == ['not_met', 'met', 'not_met']
    assert result['criteria'][0]['requirement_id'] == 'REQ-1'
    assert result['alternatives'][1]['checks'][0]['sources'] == ['TEST-B']
    source['comparison_rows'][1]['evaluations'][0]['values']['configurationId'] = 'baseline-B'
    result = evaluate(prompt, source)['comparison']
    assert result['preferred_record_ids'] == []
    assert result['alternatives'][1]['checks'][0]['status'] == 'unknown'


def test_recorded_requirement_and_objective_replace_manual_entry():
    source = fixture()
    source['comparison_requirements'] = [{
        'record_id': 'REQ-TEMP',
        'values': {'comparisonProperty': 'temperature', 'operator': '<=', 'limit': 80, 'unit': 'degC'},
    }]
    source['comparison_objectives'] = ['Minimize incremental cost among feasible alternatives']
    result = evaluate('Compare recorded options.', source)['comparison']
    assert result['criteria'][0]['requirement_id'] == 'REQ-TEMP'
    assert result['preferred_record_ids'] == ['C']


def test_incomplete_graph_view_cannot_return_a_preferred_option():
    source = fixture()
    source['view'] = {'truncated': True}
    with pytest.raises(ValueError, match='investigation evidence is incomplete'):
        evaluate(QUESTION, source)


def test_invalid_paired_measurement_blocks_otherwise_feasible_option():
    source = fixture()
    source['comparison_requirements'] = [{
        'record_id': 'fit',
        'values': {'configurationId': 'R1', 'comparisonCalculation': 'difference',
                   'minuendProperty': 'shaftDiameter', 'subtrahendProperty': 'boreDiameter',
                   'lowerLimit': 20, 'upperLimit': 40, 'unit': 'um'},
    }]
    good = source['comparison_rows'][1]['evaluations'][0]['values']
    good.update(configurationId='R1', shaftDiameter='50.030', shaftDiameter_unit='mm',
                boreDiameter='50.000', boreDiameter_unit='mm')
    source['comparison_rows'][1]['evaluations'].append({
        'record_id': 'invalid',
        'values': {'configurationId': 'R1', 'shaftDiameter': 'bad', 'shaftDiameter_unit': 'mm'},
    })
    comparison = evaluate(QUESTION, source)['comparison']
    assert comparison['preferred_record_ids'] == []
    check = comparison['alternatives'][1]['checks'][-1]
    assert check['status'] == 'unknown'
    assert check['invalid_sources'] == ['invalid']


def test_recorded_constraint_ignores_measurements_from_another_configuration():
    source = fixture()
    source['comparison_objectives'] = ['Minimize cost']
    source['comparison_requirements'] = [{
        'record_id': 'thermal',
        'values': {'comparisonProperty': 'temperature', 'operator': '<=', 'limit': 80,
                   'unit': 'degC', 'configurationId': 'R1'},
    }]
    for alternative in source['comparison_rows']:
        alternative['evaluations'][0]['values']['configurationId'] = 'R1'
    baseline = evaluate('Compare recorded options.', source)['comparison']
    assert baseline['preferred_record_ids'] == ['C']
    source['comparison_rows'][2]['evaluations'][0]['values']['configurationId'] = 'R2'
    result = evaluate('Compare recorded options.', source)['comparison']
    assert result['preferred_record_ids'] == []
    assert result['alternatives'][2]['checks'][0]['status'] == 'unknown'

def test_focused_option_review_cites_source_without_ranking():
    from backend.agentic_service.decision_comparison import evaluate

    evidence = {
        'view': {'type': 'decision-evidence', 'truncated': False},
        'comparison_rows': [{
            'option': 'Monitor fit',
            'option_record_id': 'option',
            'option_values': {'comment': 'Measure shaft minus bore.'},
            'evaluations': [{'record_id': 'plan', 'label': 'Inspection plan', 'values': {}}],
        }],
        'comparison_findings': [{'label': 'Different bore limits', 'values': {'comment': 'Confirm the drawing.'}}],
    }
    result = evaluate('Compare alternatives', evidence)
    assert 'A preferred option requires linked decision criteria' in result['business_summary']
    assert 'Measure shaft minus bore. Evidence: Inspection plan' in result['business_summary']
    assert 'Different bore limits. Confirm the drawing.' in result['business_summary']
    assert 'comparison' not in result

def test_8d_status_text_alone_cannot_unlock_permanent_correction():
    evidence = fixture()
    evidence['comparison_case'] = {
        'decisionMethod': '8D', 'rootCauseStatus': 'verified', 'escapePointStatus': 'verified',
    }
    result = evaluate(QUESTION, evidence)
    assert result['disposition'] == 'd4_evidence_required'
    assert result['comparison']['preferred_record_ids'] == []
    assert result['comparison']['alternatives']


def test_8d_case_without_criteria_still_reports_d4_hold():
    evidence = fixture()
    evidence['view'] = {'type': 'decision-evidence'}
    evidence['comparison_case'] = {'decisionMethod': '8D'}
    result = evaluate('Review recorded alternatives.', evidence)
    assert result['disposition'] == 'd4_evidence_required'
