"""Agentic control in the IIF form: tags and handoffs, validated, never widening what an agent may do."""
import importlib.util
from pathlib import Path

import pytest
import yaml

from backend.agentic_service import agent_handoffs
from backend.agentic_service.catalog_contract import validate_catalog
from backend.agentic_service.catalog_loader import load_catalog

ROOT = Path(__file__).resolve().parents[2]


def _catalog():
    return {'agents': [dict(id='lead', name='Lead', tools=['read']), dict(id='a', name='A', tools=['write'], approval_required=True),
                       dict(id='b', name='B', tools=['read'])],
            'tools': [dict(id='read', service='graph', method='GET', path='/r', transport='openapi', mutates=False),
                      dict(id='write', service='graph', method='POST', path='/w', transport='openapi', mutates=True)],
            'mcp_servers': [], 'workflows': []}


def test_orchestrator_delegates_and_agents_hand_back():
    result = agent_handoffs.apply(_catalog(), {'orchestrators': {'lead': ['a', 'b']}, 'tags': {'Team': ['lead', 'a']}})
    agents = {agent['id']: agent for agent in validate_catalog(result)['agents']}
    assert agents['lead']['can_handoff_to'] == ['a', 'b']
    assert agents['a']['can_handoff_to'] == ['lead'] and agents['a']['tag'] == 'Team'
    assert 'tag' not in agents['b']
    assert agents['a']['tools'] == ['write'] and agents['a']['approval_required'] is True   # unchanged


@pytest.mark.parametrize('config', [{'orchestrators': {'lead': ['missing']}}, {'orchestrators': {'lead': ['lead']}},
                                    {'tags': {'X': ['a'], 'Y': ['a']}}, {'tags': {'X': ['missing']}}])
def test_bad_config_is_rejected(config):
    with pytest.raises(ValueError):
        agent_handoffs.apply(_catalog(), config)


def test_contract_rejects_unknown_handoff():
    catalog = _catalog()
    catalog['agents'][0]['can_handoff_to'] = ['nobody']
    with pytest.raises(ValueError, match='invalid handoffs'):
        validate_catalog(catalog)


def test_shipped_config_covers_every_registered_agent():
    agents = load_catalog()['agents']
    assert all(agent.get('tag') and agent['can_handoff_to'] for agent in agents)


def test_iif_export_keeps_eif_controls(tmp_path):
    spec = importlib.util.spec_from_file_location('export_agents', ROOT / 'deploy/integrations/iif/export_agents.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    files = module.export(tmp_path)
    assert len(files) == len(load_catalog()['agents'])
    text = (tmp_path / 'eif_ontology_governor.yaml').read_text(encoding='utf-8')
    body = yaml.safe_load(text)
    assert set(body) == {'name', 'description', 'system_prompt', 'tools', 'can_handoff_to', 'tag'}
    assert body['tools'] == [] and 'orchestration_Agent' in body['can_handoff_to'] and 'EIF Ontology Orchestrator' in body['can_handoff_to']
    assert '# EIF tools that change data' in text and 'none\n' not in text.splitlines()[3]
