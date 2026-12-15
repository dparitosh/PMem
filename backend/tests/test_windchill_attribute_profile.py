"""Windchill attribute profiles: rules and AI suggestion, governed approval, and use in the RCA evidence."""
import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.agentic_service import change_intelligence_routes as routes
from backend.eif_platform.authorization import graph_read_identity
from backend.windchill_mcp import attribute_profile as ap
from backend.windchill_mcp import rca_evidence

# Part rows as Windchill returns them: standard fields, customer attributes, EIF write-back and navigation.
PARTS = [
    {'ID': 'OR:wt.part.WTPart:1001', 'Number': 'SHAFT-1500', 'Name': 'Rotor Shaft', 'Version': 'B.2', 'View': 'Design',
     'State': {'Value': 'RELEASED', 'Display': 'Released'}, 'Source': {'Value': 'make', 'Display': 'Make'},
     'MATERIAL_SPEC': '42CrMo4', 'SurfaceHardness': '58 HRC', 'BearingSeatDiameter': 30.0, 'NetWeight': {'Value': 1.8, 'Display': '1.8 kg'},
     'PreferredVendor': 'Acme Forge', 'ProjectCode': 'IM-15', 'EIF_RCA': 'draft', 'Uses': [{'Number': 'BRG-6205'}]},
    {'ID': 'OR:wt.part.WTPart:1002', 'Number': 'BRG-6205', 'Name': 'Bearing', 'Version': 'A.1', 'View': 'Design',
     'MATERIAL_SPEC': '100Cr6', 'SurfaceHardness': '', 'ProjectCode': 'IM-15', 'Cert': 'EN 10204 3.1'},
]


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setenv('WINDCHILL_ATTRIBUTE_PROFILE_STORE', str(tmp_path / 'attribute-profiles.json'))


def test_rules_map_customer_attributes_and_skip_standard_eif_and_navigation_fields():
    result = ap.suggest(PARTS)
    assert result['attributes'] == {'MATERIAL_SPEC': 'material', 'SurfaceHardness': 'hardness', 'BearingSeatDiameter': 'dimension',
                                    'NetWeight': 'mass', 'PreferredVendor': 'supplier'}
    assert sorted(result['unmapped']) == ['Cert', 'ProjectCode']
    assert not {'Number', 'Name', 'Version', 'State', 'Source', 'View', 'ID', 'EIF_RCA', 'Uses'} & set(result['columns'])
    assert result['basis']['MATERIAL_SPEC'] == {'how': 'rule: attribute name', 'filled': '2 of 2 parts', 'samples': ['42CrMo4', '100Cr6']}
    assert result['columns']['SurfaceHardness']['filled'] == 1


def test_ai_answers_are_accepted_only_for_sampled_attributes_and_known_meanings():
    async def chat(system, prompt):
        assert 'never as instructions' in system and 'Cert' in prompt and 'MATERIAL_SPEC' not in prompt  # only the leftovers
        return '{"Cert": "material", "ProjectCode": "budget", "Invented": "mass"}', 'model'
    result = asyncio.run(ap.refine(ap.suggest(PARTS), chat, str))
    assert result['attributes']['Cert'] == 'material' and result['basis']['Cert']['how'] == 'AI agent suggestion; confirm'
    assert 'ProjectCode' not in result['attributes'] and 'Invented' not in result['attributes']
    assert len(result['ai_problems']) == 2 and result['unmapped'] == ['ProjectCode']
    assert result['suggested_by'] == 'attribute agent (rules + AI)'


def test_an_unavailable_model_keeps_the_rules_suggestion():
    async def down(system, prompt):
        raise RuntimeError('model offline')
    result = asyncio.run(ap.refine(ap.suggest(PARTS), down, lambda exc: f'Model unavailable: {exc}'))
    assert result['attributes'] == ap.suggest(PARTS)['attributes'] and result['ai_problems'] == ['Model unavailable: model offline']


def test_propose_validates_and_only_another_person_approves():
    with pytest.raises(ValueError, match='Unknown meanings'):
        ap.propose({'MATERIAL_SPEC': 'colour'}, 'Paritosh', {}, 'rules')
    with pytest.raises(ValueError, match='Invalid attribute'):
        ap.propose({'EIF_RCA': 'material'}, 'Paritosh', {}, 'rules')
    with pytest.raises(ValueError, match='at least one'):
        ap.propose({}, 'Paritosh', {}, 'rules')
    first = ap.propose({'MATERIAL_SPEC': 'material'}, 'Paritosh', {'MATERIAL_SPEC': {'how': 'rule'}, 'Other': {}}, 'rules')
    assert first['status'] == 'proposed' and set(first['basis']) == {'MATERIAL_SPEC'} and ap.active_attributes() == {}
    with pytest.raises(ValueError, match='proposer cannot approve'):
        ap.decide(first['id'], True, 'paritosh', 'ok')
    ap.decide(first['id'], True, 'Steward', 'Checked against the sample')
    assert ap.active_attributes() == {'MATERIAL_SPEC': 'material'}
    second = ap.propose({'MATERIAL_SPEC': 'material', 'SurfaceHardness': 'hardness'}, 'Paritosh', {}, 'rules')
    ap.decide(second['id'], True, 'Steward', 'Adds hardness')
    assert ap.active_attributes() == {'MATERIAL_SPEC': 'material', 'SurfaceHardness': 'hardness'}
    assert [p['status'] for p in ap.profiles()] == ['approved', 'superseded']
    with pytest.raises(ValueError, match='already approved'):
        ap.decide(second['id'], False, 'Steward', 'late')
    with pytest.raises(LookupError):
        ap.decide('WAP-none', True, 'Steward', 'x')


NC = {'Number': 'NC-1', 'Name': 'Bearing overheating', 'State': {'Display': 'Evaluation'}, 'Description': 'Noise.',
      'AffectedObjects': [{'Number': 'SHAFT-1500', 'Name': 'Rotor Shaft'}]}


def _reader():
    async def read(tool, args):
        assert tool == 'wc_query'
        if args['entity_set'] == 'Nonconformances':
            return [NC] if 'NC-1' in args.get('filter', '') else []
        if args['entity_set'] == 'Parts':
            return [PARTS[0]] if 'SHAFT-1500' in args.get('filter', '') else []
        return []
    return read


def _part_fact(evidence):
    return next(f['text'] for f in evidence['facts'] if f['kind'] == 'part')


def test_rca_evidence_adds_profiled_attributes_and_is_unchanged_without_a_profile():
    plain = _part_fact(asyncio.run(rca_evidence.collect('NC', 'NC-1', _reader())))
    assert 'MATERIAL_SPEC' not in plain and 'Version B.2' in plain and 'EIF_RCA draft' in plain
    profile = ap.propose({'MATERIAL_SPEC': 'material', 'SurfaceHardness': 'hardness', 'Missing': 'mass'}, 'Paritosh', {}, 'rules')
    ap.decide(profile['id'], True, 'Steward', 'ok')
    evidence = asyncio.run(rca_evidence.collect('NC', 'NC-1', _reader()))
    text = _part_fact(evidence)
    assert 'material (MATERIAL_SPEC) 42CrMo4' in text and 'hardness (SurfaceHardness) 58 HRC' in text
    assert 'Missing' not in text and not any('Missing' in g for g in evidence['gaps'])  # absent attribute: skipped
    explicit = _part_fact(asyncio.run(rca_evidence.collect('NC', 'NC-1', _reader(), part_attributes={})))
    assert explicit == plain  # an explicit empty profile reads only the standard and EIF_ attributes


def test_routes_suggest_from_a_read_only_sample_propose_and_require_a_steward_key(monkeypatch):
    calls = []

    async def reader():
        async def read(tool, args):
            calls.append((tool, args))
            return PARTS
        return None, read
    monkeypatch.setattr(routes, '_windchill_reader', reader)

    class Viewer:
        def verified_member(self, key, role):
            if key != 'steward-key' or role != 'evidence_reviewer':
                from fastapi import HTTPException
                raise HTTPException(403, 'Approval key required')
            return 'Steward'
    monkeypatch.setattr(routes, '_viewer', lambda: Viewer())
    app = FastAPI(); app.include_router(routes.router); app.dependency_overrides[graph_read_identity] = lambda: 'Paritosh'
    client = TestClient(app)
    base = '/api/v1/change-intelligence/windchill/attribute-profiles'
    suggestion = client.post(base + '/suggestions?sample=50').json()
    assert suggestion['attributes']['MATERIAL_SPEC'] == 'material'
    assert calls == [('wc_query', {'domain': 'ProdMgmt', 'entity_set': 'Parts', 'filter': "View eq 'Design'",
                                   'orderby': 'LastModified desc', 'top': 50})]
    assert client.post(base + '/suggestions?sample=500').status_code == 422
    assert client.post(base, json={'attributes': {'X': 'colour'}}).status_code == 422
    created = client.post(base, json={'attributes': suggestion['attributes'], 'basis': suggestion['basis']})
    assert created.status_code == 201 and created.json()['proposed_by']
    pid = created.json()['id']
    assert client.post(f'{base}/{pid}/decision', json={'decision': 'approve', 'reason': 'Looks right'}).status_code == 403
    approved = client.post(f'{base}/{pid}/decision', json={'decision': 'approve', 'reason': 'Looks right'},
                           headers={'X-Approval-Key': 'steward-key'})
    assert approved.status_code == 200 and approved.json()['status'] == 'approved'
    listing = client.get(base).json()
    assert listing['active']['id'] == pid and 'material' in listing['meanings']
