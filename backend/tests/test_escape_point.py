import pytest

from backend.agentic_service import escape_point as ep
from backend.windchill_mcp import contract

RESULT = {'change_order': {'id': 'CHG-INV-031'},
          'findings': {'occurrence_cause': ['QIF-117-001', 'TEST-117-THERMAL'], 'escape_point': []},
          'evidence': [{'id': 'QIF-117-001', 'title': 'QIF-117-001 shaft-seat inspection', 'lot': 'LOT-24-117', 'value': '30.032', 'result': 'Out of tolerance'},
                       {'id': 'QIF-118-001', 'title': 'Comparison', 'lot': 'LOT-24-118', 'value': '30.015', 'result': 'Conforming'}]}


def test_proposal_cites_failed_occurrence_evidence_only():
    p = ep.propose(RESULT)
    assert p['basis'] == ['QIF-117-001'] and '30.032' in p['text'] and 'LOT-24-117' in p['text'] and p['digest']


def test_no_failed_evidence_no_proposal():
    p = ep.propose({**RESULT, 'evidence': RESULT['evidence'][1:]})
    assert p['text'] is None and p['reason']


def test_proposal_alone_is_not_evidence():
    out = ep.apply(RESULT, None)
    assert out['findings']['escape_point'] == [] and out['escape_point']['proposal']['text']


def test_confirmation_adds_evidence_with_reviewer():
    record = ep.confirmation_record('CHG-INV-031', 'Escape point: final inspection skipped the shaft diameter', 'q.lead', ep.propose(RESULT))
    out = ep.apply(RESULT, record)
    assert record['text'].startswith('final inspection') and record['edited']
    assert out['findings']['escape_point'] == ['EIF-ESCAPE-CHG-INV-031']
    assert any(e['id'] == 'EIF-ESCAPE-CHG-INV-031' and 'q.lead' in e['result'] for e in out['evidence'])


@pytest.mark.parametrize('text', ['short', 'x' * 1001])
def test_confirmation_text_bounds(text):
    with pytest.raises(ValueError):
        ep.confirmation_record('CHG-INV-031', text, 'q', {})


def test_capa_write_is_patch_with_confirm():
    tool, args = contract.capa_description_update('OR:com.ptc.qualitymanagement.capa.CAPARequest:123', 'Escape point: x')
    assert tool == 'wc_write_entity' and args['method'] == 'PATCH' and args['confirm'] is True and args['body'] == {'Description': 'Escape point: x'}
    with pytest.raises(contract.ContractError):
        contract.capa_description_update('OR:x:1', '')


def test_confirmed_escape_point_is_a_fact_the_agent_can_cite():
    from backend.agentic_service import change_investigation as ci
    record = ep.confirmation_record('CHG-INV-031', 'final inspection skipped the shaft diameter', 'q.lead', ep.propose(RESULT))
    result = ep.apply({**RESULT, 'options': [], 'rules': {'rules': []}, 'engine_choice': None}, record)
    facts = ci.recommendation_context(result)['evidence']
    assert any(f['source'] == 'EIF-ESCAPE-CHG-INV-031' and 'shaft diameter' in f['text'] for f in facts)
