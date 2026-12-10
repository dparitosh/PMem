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
    return {'id': i, 'title': 'Sort lot 24-117', 'action_type': t, 'addresses': addresses, 'description': 'Measure every shaft seat',
            'parts': list(parts), 'evidence': ['E1'], 'effort': 'low', 'risk': 'low', 'verification': 'Seat within tolerance on 100%'}


GOOD = {'options': [_opt('O1', 'corrective', ['C1'], ('SHAFT-1500', 'IM-1500')), _opt('O2', 'preventive', ['C2'])],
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
    assert not out['accepted'] and len(calls) == 2
    text = ' '.join(out['problems'])
    assert 'HOUS-9999' in text and 'No option addresses C2' in text and 'ruled-out' in text
