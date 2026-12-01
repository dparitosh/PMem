"""Function adapters for read-only KPI decision evidence through Agentic Control."""
import re

from AgentsRegistry.CodedTools.eif_dt_graph import run_agentic_tool

AGENT = 'kpi-decision-assistant'
_DIGEST = re.compile(r'[0-9a-f]{64}')
_TABLES = ('eif_analytics_fact_kpi', 'eif_analytics_fact_measure', 'eif_analytics_ods_value',
           'eif_analytics_dim_entity', 'eif_analytics_fact_link', 'eif_analytics_profile_dim',
           'eif_analytics_profile_link', 'eif_analytics_profile_measure')


def eif_dt_list_kpi_marts(dataset_id: str = '', offset: int = 0) -> dict:
    """List retained business marts, newest first, optionally for one semantic dataset."""
    if dataset_id and not _DIGEST.fullmatch(dataset_id):
        raise ValueError('Select a 64-character semantic dataset ID')
    if type(offset) is not int or offset < 0:
        raise ValueError('Offset must be a non-negative integer')
    return run_agentic_tool(AGENT, 'analytics.marts', {'dataset_id': dataset_id, 'offset': offset})


def eif_dt_read_kpi_mart(mart_id: str) -> dict:
    """Read one mart's retained receipt (model, dataset and load evidence)."""
    if not _DIGEST.fullmatch(mart_id or ''):
        raise ValueError('Select a 64-character mart ID')
    return run_agentic_tool(AGENT, 'analytics.mart', {'mart_id': mart_id})


def eif_dt_read_kpi_rows(mart_id: str, table: str = 'eif_analytics_fact_kpi', offset: int = 0) -> dict:
    """Read a page of KPI, measure, ODS value, entity or link rows from one mart."""
    if not _DIGEST.fullmatch(mart_id or ''):
        raise ValueError('Select a 64-character mart ID')
    if table not in _TABLES:
        raise ValueError('Select one of: ' + ', '.join(_TABLES))
    if type(offset) is not int or offset < 0:
        raise ValueError('Offset must be a non-negative integer')
    result = run_agentic_tool(AGENT, 'analytics.mart.rows', {'mart_id': mart_id, 'table': table, 'offset': offset})
    if result.get('mart_id') != mart_id or result.get('table') != table:
        raise ValueError('Mart response changed the selected mart or table')
    return {**result, 'advisory_only': True}
