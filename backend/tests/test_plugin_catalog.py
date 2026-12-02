"""Plugin agents/tools are opt-in, typed and gated; catalog approval flags tell the truth."""
import json
from pathlib import Path

import pytest

from backend.agentic_service import plugin_catalog
from backend.agentic_service.catalog_loader import load_catalog

CATALOG = Path(__file__).resolve().parents[1] / 'agentic_service' / 'catalog.json'
SEMANTICA_WRITES = {'add_entity', 'add_relationship', 'update_node', 'delete_node', 'record_decision'}


def test_no_plugins_by_default(monkeypatch):
    monkeypatch.delenv('EIF_PLUGINS_ENABLED', raising=False)
    data = load_catalog(CATALOG)
    assert not [t for t in data['tools'] if t.get('plugin')]
    assert not [a for a in data['agents'] if a.get('plugin')]


def test_enabled_plugins_add_typed_agents_and_tools(monkeypatch):
    monkeypatch.setenv('EIF_PLUGINS_ENABLED', 'eif-mbse,computer-oem-npi')
    data = load_catalog(CATALOG)
    tools = {t['id']: t for t in data['tools']}
    assert tools['mbse.import']['service'] == 'plugin:eif-mbse' and tools['mbse.import']['mutates'] is True
    assert tools['coem.assess']['service'] == 'plugin:computer-oem-npi' and tools['coem.assess']['mutates'] is False
    assert not any(t['id'].startswith('coem.') and t['mutates'] for t in data['tools']), 'OEM NPI exposes read tools only'
    agents = {a['id']: a for a in data['agents']}
    assert agents['plugin-eif-mbse-mbse-model-agent']['tools'] == [
        'mbse.import', 'mbse.visualize', 'smw.template', 'smw.preview', 'cameo.template', 'cameo.validate']
    assert agents['plugin-computer-oem-npi-oem-npi-golden-config-agent']['tools'] == ['coem.model', 'coem.assess', 'coem.rules']


def test_unknown_plugin_fails_loudly(monkeypatch):
    monkeypatch.setenv('EIF_PLUGINS_ENABLED', 'no-such-plugin')
    with pytest.raises(ValueError, match='no-such-plugin'):
        load_catalog(CATALOG)


def test_plugin_endpoint_auth_and_approval_path(monkeypatch):
    monkeypatch.setenv('EIF_PLUGINS_ENABLED', 'eif-mbse')
    monkeypatch.setenv('MBSE_PLUGIN_URL', 'http://127.0.0.1:8180/')
    monkeypatch.setenv('MBSE_PLUGIN_TOKEN', 'plugin-token-for-tests')
    from backend.agentic_service.router import _base
    from backend.agentic_service.transport_auth import downstream_inputs
    assert _base('plugin:eif-mbse') == 'http://127.0.0.1:8180'
    assert plugin_catalog.auth_headers('plugin:eif-mbse') == {'Authorization': 'Bearer plugin-token-for-tests'}
    tool = {'id': 'mbse.import', 'mutates': True, 'plugin': 'eif-mbse'}
    # Approval is enforced by the plan gate; no platform approval token is sent to a plugin.
    assert downstream_inputs(tool, {'model': 'x', 'approval_token': 'secret'}, 'alice') == {'model': 'x'}
    monkeypatch.delenv('MBSE_PLUGIN_URL')
    with pytest.raises(ValueError, match='MBSE_PLUGIN_URL'):
        _base('plugin:eif-mbse')


def test_every_mutating_workflow_step_declares_approval():
    data = json.loads(CATALOG.read_text(encoding='utf-8'))
    tools = {t['id']: t for t in data['tools']}
    missing = [(w['id'], s['tool_id']) for w in data['workflows'] for s in w['steps']
               if tools[s['tool_id']]['mutates'] and s.get('approval_required') is not True]
    assert missing == []


def test_semantica_mcp_tools_are_stateless_reads():
    data = json.loads(CATALOG.read_text(encoding='utf-8'))
    mcp_tools = [t for t in data['tools'] if t['transport'] == 'mcp']
    assert {t['name'] for t in mcp_tools} == {'extract_entities', 'extract_relations', 'run_reasoning'}
    assert all(t['mutates'] is False and t['server_id'] == 'semantica' for t in mcp_tools)
    assert not {t['name'] for t in mcp_tools} & SEMANTICA_WRITES
    used = {tool for agent in data['agents'] for tool in agent['tools']}
    assert {t['id'] for t in mcp_tools} <= used, 'every catalogued MCP tool is reachable by an agent'
    holder = [a for a in data['agents'] if set(a['tools']) & {t['id'] for t in mcp_tools}]
    assert [a['id'] for a in holder] == ['semantic-extraction']
