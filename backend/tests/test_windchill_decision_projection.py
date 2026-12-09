"""The projection built from an EIF investigation passes the decision gate only with both recorded findings."""
from backend.ceim.decision_validation import validate_case
from backend.windchill_mcp import decision_projection, event_sync

CR = 'urn:windchill:change:00008'


def _investigation(escape=('INSP-FINAL-117',)):
    passing = [{'outcome': 'PASS'}, {'outcome': 'PASS'}]
    return {
        'change_order': {'id': 'CHG-INV-031'}, 'configuration': 'CFG-IM1500-B', 'engine_choice': 'OPT-B',
        'affected_items': [{'id': 'SHAFT-1500-B'}, {'id': 'BRG-6206-CN-A'}],
        'options': [{'id': 'OPT-A', 'checks': [{'outcome': 'FAIL'}, {'outcome': 'PASS'}]}, {'id': 'OPT-B', 'checks': passing}],
        'findings': {'occurrence_cause': ['QIF-117-001', 'TEST-117-THERMAL'], 'escape_point': list(escape)},
    }


def test_recorded_occurrence_and_escape_evidence_verify_the_feasible_option():
    projection = decision_projection.build(_investigation(), CR)
    result = validate_case(projection['turtle'], projection['case_iri'], CR)
    assert result['conforms'] is True
    assert result['revision_matched_correction_options'] == [projection['option_iri']] == ['urn:eif:option:OPT-B']


def test_missing_escape_point_keeps_the_hold():
    projection = decision_projection.build(_investigation(escape=()), CR)
    result = validate_case(projection['turtle'], projection['case_iri'], CR)
    assert result['conforms'] is False and result['revision_matched_correction_options'] == []


def test_incomplete_investigation_builds_nothing():
    assert decision_projection.build({**_investigation(), 'configuration': None}, CR) is None
    assert decision_projection.build({**_investigation(), 'engine_choice': None}, CR) is None


def test_attach_links_the_change_by_iri_and_versions_the_event_by_evidence():
    body = {'event_id': '00008-v1', 'change_id': '00008', 'issue_id': 'CHG-INV-031', 'records': {'change_number': '00008'}}
    first = event_sync.attach_investigation(body, _investigation())
    assert first['change_id'] == CR and first['decision_type'] == 'permanent_correction'
    assert first['configuration_context'] == 'urn:eif:configuration:CFG-IM1500-B'
    assert first['event_id'].startswith('00008-v1-e') and first['records']['change_number'] == '00008'
    assert event_sync.attach_investigation(body, _investigation())['event_id'] == first['event_id']
    assert event_sync.attach_investigation(body, _investigation(escape=('OTHER',)))['event_id'] != first['event_id']
    assert event_sync.attach_investigation(body, None) is body


def test_capa_summary_escape_point_becomes_evidence_for_shared_parts():
    rows = [{'Number': '0000010008', 'Description': 'Containment done.\nEscape point: seat diameter not measured at OP-020 for lot 24-117',
             'AffectedObjects': [{'Number': 'SHAFT-1500'}, {'Number': 'IM-1500'}]},
            {'Number': '0000000005', 'Description': 'No escape line', 'AffectedObjects': [{'Number': 'SHAFT-1500'}]},
            {'Number': '0000000006', 'RequestAdditionalInformation': 'escape point: other', 'AffectedObjects': [{'Number': 'HS-100000'}]}]
    escapes = event_sync.capa_escape_points(rows)
    assert [e['capa'] for e in escapes] == ['0000010008', '0000000006']
    assert escapes[0]['finding'].startswith('seat diameter not measured')
    investigation = event_sync.add_escape_points(_investigation(escape=()), escapes, {'OP-020', 'SHAFT-1500', 'BRG-6206-CN'})
    assert investigation['findings']['escape_point'] == ['WC-CAPA-0000010008']
    projection = decision_projection.build(investigation, CR)
    assert validate_case(projection['turtle'], projection['case_iri'], CR)['revision_matched_correction_options'] == ['urn:eif:option:OPT-B']


def test_no_matching_capa_leaves_the_investigation_unchanged():
    base = _investigation(escape=())
    assert event_sync.add_escape_points(base, [{'capa': 'X1', 'finding': 'f', 'parts': ['OTHER']}], {'SHAFT-1500'}) is base
