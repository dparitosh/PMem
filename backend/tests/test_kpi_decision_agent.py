"""KPI decision assistant and Knowledge Companion are registered in Agentic Control."""
import datetime
import importlib.util
import sys
import types
from pathlib import Path

import pytest

from backend.agentic_service.catalog_loader import load_catalog
from backend.agentic_service.agent_usage import PURPOSES

KPI_READS = {'analytics.datasets', 'analytics.models', 'analytics.marts', 'analytics.mart',
             'analytics.mart.rows', 'analytics.dataset.values', 'analytics.history.values', 'analytics.history.entity'}


@pytest.fixture(scope='module')
def catalog():
    return load_catalog()


def test_kpi_and_companion_agents_are_registered(catalog):
    agents = {agent['id']: agent for agent in catalog['agents']}
    assert {'kpi-decision-assistant', 'knowledge-companion'} <= set(agents)
    for identifier in ('kpi-decision-assistant', 'knowledge-companion'):
        assert identifier in PURPOSES
        assert agents[identifier]['approval_required'] is False
        assert agents[identifier]['prompt_policy_version']


def test_kpi_tools_are_read_only_pipeline_routes(catalog):
    tools = {tool['id']: tool for tool in catalog['tools']}
    for identifier in KPI_READS:
        tool = tools[identifier]
        assert tool['service'] == 'data_pipeline' and tool['method'] == 'GET'
        assert tool['mutates'] is False and tool['path'].startswith('/pipeline/semantic/')


def test_decision_agents_hold_no_mutating_tools(catalog):
    tools = {tool['id']: tool for tool in catalog['tools']}
    for agent in catalog['agents']:
        if agent['id'] in {'kpi-decision-assistant', 'knowledge-companion'}:
            assert all(tools[name]['mutates'] is False for name in agent['tools'])
    kpi = next(agent for agent in catalog['agents'] if agent['id'] == 'kpi-decision-assistant')
    assert KPI_READS <= set(kpi['tools'])
    assert 'never compute, estimate or invent a KPI value' in kpi['system_prompt']


class _Cursor:
    def __init__(self, rows):
        self.rows, self.statements = rows, []

    def execute(self, sql, params=None):
        self.statements.append((sql, params))

    def fetchall(self):
        return self.rows


class _Ctx:
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self.value

    def __exit__(self, *exc):
        return False


def test_mart_listing_is_read_only_and_paged(monkeypatch):
    from backend.data_pipeline_service import semantic_catalog
    stamp = datetime.datetime(2026, 11, 29, tzinfo=datetime.timezone.utc)
    rows = [('a' * 64, 'm' * 64, 'd' * 64, stamp, 'Bearing decision mart', '1.0.0', 'approved')]
    cursor = _Cursor(rows)
    db = types.SimpleNamespace(transaction=lambda: _Ctx(None), cursor=lambda: _Ctx(cursor))
    monkeypatch.setattr(semantic_catalog, 'PostgresRegistry',
                        lambda namespace: types.SimpleNamespace(_connect=lambda: _Ctx(db)))
    result = semantic_catalog.analytics_marts(dataset_id='', offset=0)
    assert result['next_offset'] is None
    assert result['marts'][0]['model_status'] == 'approved'
    assert result['marts'][0]['created_at'] == stamp.isoformat()
    assert cursor.statements[0][0] == 'SET TRANSACTION READ ONLY'


def _load_iif_kpi(monkeypatch, calls):
    root = Path('deploy/integrations/iif')
    graph = types.ModuleType('AgentsRegistry.CodedTools.eif_dt_graph')
    graph.run_agentic_tool = lambda agent, tool, args: calls.append((agent, tool, args)) or {
        'mart_id': args.get('mart_id'), 'table': args.get('table'), 'rows': []}
    for name in ('AgentsRegistry', 'AgentsRegistry.CodedTools'):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setitem(sys.modules, 'AgentsRegistry.CodedTools.eif_dt_graph', graph)
    spec = importlib.util.spec_from_file_location('eif_dt_kpi', root / 'AgentsRegistry/CodedTools/eif_dt_kpi.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_iif_kpi_adapter_routes_through_agentic_control(monkeypatch):
    calls = []
    kpi = _load_iif_kpi(monkeypatch, calls)
    result = kpi.eif_dt_read_kpi_rows('a' * 64)
    assert calls[-1] == ('kpi-decision-assistant', 'analytics.mart.rows',
                         {'mart_id': 'a' * 64, 'table': 'eif_analytics_fact_kpi', 'offset': 0})
    assert result['advisory_only'] is True
    with pytest.raises(ValueError):
        kpi.eif_dt_read_kpi_rows('not-a-mart')
    with pytest.raises(ValueError):
        kpi.eif_dt_read_kpi_rows('a' * 64, table='pg_user')
    with pytest.raises(ValueError):
        kpi.eif_dt_list_kpi_marts(dataset_id='x')


def test_iif_installer_ships_kpi_agent_files():
    installer = Path('deploy/integrations/iif/eif_dt_install.ps1').read_text(encoding='utf-8')
    for name in ('eif_dt_kpi.py', 'eif_dt_kpi_tools.py', 'eif_dt_kpi_decision_assistant.yaml'):
        assert name in installer
