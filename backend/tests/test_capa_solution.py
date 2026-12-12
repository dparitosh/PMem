"""Solution agent: options per cause, BOM where-used, gate, reviewer selection."""
import asyncio
import json

import pytest

from backend.agentic_service import solution_agent as sa

PARTS = {'SHAFT-1500': {'UsedBy': [{'Number': 'ASM-ROT-1500'}], 'Uses': []},
         'ASM-ROT-1500': {'UsedBy': [{'Number': 'IM-1500'}]}, 'IM-1500': {'UsedBy': []}}


async def read(tool, args):
    if args['entity_set'] == 'Parts':
        names = [n.split("'")[1] for n in args['filter'].split(' or ')]
        return [{'Number': n, **PARTS[n]} for n in names if n in PARTS]
    return [{'Number': 'CAPA-IM-0001', 'Plan': {'Number': '00003', 'Name': 'Plan', 'State': 'In Work',
             'Actions': [{'ActionID': 'A1', 'ActionType': 'Containment', 'Description': 'Quarantine lot 24-117'}]}}]


def test_where_used_walks_to_the_top_assembly():
    bom = asyncio.run(sa.structure(read, ['SHAFT-1500']))
    assert bom['where_used']['SHAFT-1500'] == [['SHAFT-1500', 'ASM-ROT-1500', 'IM-1500']]
    assert set(bom['all_parts']) == {'SHAFT-1500', 'ASM-ROT-1500', 'IM-1500'}


RCA = {'accepted': True, 'analysis_digest': 'r1', 'confirmation': None,
       'analysis': {'causes': [{'id': 'C1', 'status': 'supported'}, {'id': 'C2', 'status': 'possible'}, {'id': 'C3', 'status': 'ruled out'}],
                    'occurrence_cause': 'C1', 'escape_point': 'C2'}}
EVIDENCE = {'record': {'kind': 'CAPA', 'number': 'CAPA-IM-0001', 'parts': ['SHAFT-1500']},
            'facts': [{'id': 'E1', 'source': 'x', 'kind': 'problem', 'text': 't'}, {'id': 'E2', 'source': 'y', 'kind': 'bom', 'text': 'u'}],
            'gaps': [], 'bom': {'all_parts': ['SHAFT-1500', 'ASM-ROT-1500', 'IM-1500'], 'where_used': {}, 'children': {}}}


def _opt(i, t, addresses, parts=('SHAFT-1500',)):
    return {'id': i, 'title': f'Sort lot 24-117, step {i}', 'action_type': t, 'addresses': addresses, 'description': 'Measure every shaft seat',
            'parts': list(parts), 'evidence': ['E1'], 'effort': 'low', 'risk': 'low', 'verification': 'Seat within tolerance on 100%'}


GOOD = {'options': [_opt('O1', 'corrective', ['C1'], ('SHAFT-1500', 'IM-1500')), _opt('O2', 'preventive', ['C2']),
                    _opt('O3', 'containment', ['C1'])],
        'recommendation': {'options': ['O1', 'O2'], 'rationale': 'Both causes covered', 'evidence': ['E1']}}


def test_accepted_recommendation_and_selection():
    async def chat(s, p):
        assert 'parts_in_structure' in json.loads(p)
        return json.dumps(GOOD), {'provider': 'test'}
    out = asyncio.run(sa.recommend(EVIDENCE, RCA, chat))
    assert out['accepted'] and out['solution']['recommendation']['options'] == ['O1', 'O2']
    sel = sa.selection_record(out, 'q.lead', ['o1'], '', out['solution_digest'])
    assert sel['options'] == ['O1']
    with pytest.raises(ValueError):
        sa.selection_record(out, 'q.lead', ['O9'], '', None)


def test_gate_rejects_unknown_parts_uncovered_escape_and_ruled_out_cause():
    bad = {'options': [_opt('O1', 'corrective', ['C1'], ('HOUS-9999',)), _opt('O2', 'corrective', ['C3'])],
           'recommendation': {'options': ['O1'], 'rationale': 'x', 'evidence': ['E1']}}
    calls = []

    async def chat(s, p):
        calls.append(p)
        return json.dumps(bad), {}
    out = asyncio.run(sa.recommend(EVIDENCE, RCA, chat))
    assert not out['accepted'] and len(calls) == 1 + sa.CORRECTIONS
    text = ' '.join(out['problems'])
    assert 'at least 3 different options; there are 2' in text
    assert 'HOUS-9999' in text and 'No option addresses C2' in text and 'ruled-out' in text


def test_prompt_has_no_sample_part_and_correction_asks_for_every_option():
    assert not any(part in sa.SYSTEM for part in PARTS)   # small models copy a sample part into their answer
    prompts = []

    async def chat(s, p):
        prompts.append(json.loads(p))
        return json.dumps(GOOD if len(prompts) == 2 else {**GOOD, 'recommendation': {**GOOD['recommendation'], 'options': ['O9']}}), {}
    out = asyncio.run(sa.recommend(EVIDENCE, RCA, chat))
    assert out['accepted'] and 'every option again' in prompts[1]['instruction']


def test_a_rejected_run_keeps_the_accepted_recommendation():
    approved = {'accepted': True, 'solution': GOOD, 'selection': {'options': ['O1']}, 'solution_digest': 'd1'}
    rejected = {'accepted': False, 'created_at': 't2', 'problems': ['bad'], 'error': None}
    kept = sa.to_store(rejected, approved)
    assert {k: kept[k] for k in approved} == approved and kept['last_attempt']['problems'] == ['bad']
    assert sa.to_store(rejected, None) is rejected and sa.to_store(rejected, rejected) is rejected
    newer = {'accepted': True, 'solution_digest': 'd2'}
    assert sa.to_store(newer, approved) is newer


def test_agent_runs_get_the_agent_time_budget():
    from backend.eif_platform.network import agent_run_timeout_seconds
    from backend.eif_platform.qos import request_budget
    for name in ('rca', 'solution', 'summary'):
        assert request_budget(f'/api/v1/change-intelligence/{name}/CAPA/0000000001') == agent_run_timeout_seconds() + 30


def test_three_options_must_differ_and_related_change_parts_are_allowed():
    causes, parts = {'C1': 'supported', 'C2': 'possible'}, {'SHAFT-1500', 'IM-1500'}
    check = lambda options: sa.gate(sa.normalize({**GOOD, 'options': options}), {'E1', 'E2'}, causes, {'C1', 'C2'}, parts)
    assert check(GOOD['options']) == []
    same = [{**o, 'title': 'Regrind the seat' + '.' * i} for i, o in enumerate(GOOD['options'])]
    assert 'Give at least 3 different options; there are 1.' in check(same)

    async def chat(s, p):
        assert json.loads(p)['parts_on_related_changes'] == ['HS-136000']
        return json.dumps({**GOOD, 'options': [*GOOD['options'][:2], _opt('O3', 'containment', ['C1'], ('HS-136000',))]}), {}
    assert asyncio.run(sa.recommend({**EVIDENCE, 'related_objects': ['HS-136000']}, RCA, chat))['accepted']


def test_a_faulty_extra_option_is_left_out_but_three_sound_ones_are_still_needed():
    faulty = {**_opt('O4', 'preventive', ['C2']), 'verification': ''}

    def run(options, recommended=('O1', 'O2')):
        async def chat(s, p):
            return json.dumps({**GOOD, 'options': options, 'recommendation': {**GOOD['recommendation'], 'options': list(recommended)}}), {}
        return asyncio.run(sa.recommend(EVIDENCE, RCA, chat))
    out = run([*GOOD['options'], faulty])
    assert out['accepted'] and [o['id'] for o in out['solution']['options']] == ['O1', 'O2', 'O3']
    assert 'Option O4: say how its effect is verified' in out['solution']['gaps'][-1]
    assert not run([*GOOD['options'][:2], faulty])['accepted']                     # only two sound options
    assert not run([*GOOD['options'], faulty], ('O1', 'O4'))['accepted']           # the faulty one is recommended


def test_instruction_word_is_not_kept_in_the_verification():
    out = sa.normalize({'options': [{**GOOD['options'][0], 'verification': 'required: measure the seat on every shaft'}]})
    assert out['options'][0]['verification'] == 'measure the seat on every shaft' and 'required:' not in sa.SYSTEM
