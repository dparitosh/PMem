"""Fixes from docs/audits/agentic-services-bug-review-2026-12-17.md (B1, B3, B5)."""
import asyncio
from pathlib import Path

import httpx
import pytest

from backend.agentic_service import solution_agent, summary_agent
from backend.windchill_mcp import orchestrator, poller, rca_evidence
from backend.windchill_mcp.client import WindchillMCPError


def test_b1_summary_reports_windchill_outage_as_unavailable():
    async def down(tool, args):
        raise WindchillMCPError('Windchill MCP returned HTTP 500 when connecting')
    with pytest.raises(rca_evidence.SourceUnavailable):
        asyncio.run(summary_agent.collect('CAPA', '0000010029', down, state={}, stores=(None, None)))


def test_b1_summary_still_reports_missing_record_as_not_found():
    async def empty(tool, args):
        return []
    with pytest.raises(LookupError) as raised:
        asyncio.run(summary_agent.collect('CR', '10026', empty, state={}, stores=(None, None)))
    assert not isinstance(raised.value, rca_evidence.SourceUnavailable)


def test_b1_learning_agent_waits_when_windchill_is_unreachable(tmp_path):
    settings = poller.Settings.from_env({'WINDCHILL_MCP_ENABLED': 'true', 'WINDCHILL_MCP_URL': 'https://example.test/mcp',
                                         'EIF_PLM_SOURCE_ID': 'windchill-prod', 'SPEED_EVENT_TOKEN': 'e', 'GRAPH_READ_TOKEN': 'read-t',
                                         'WINDCHILL_MCP_STATE_FILE': str(tmp_path / 's.json')})
    transport = httpx.MockTransport(lambda request: httpx.Response(503, json={'detail': 'Windchill is not reachable'}))
    status, detail = asyncio.run(orchestrator._summary_runner('CAPA')('0000010029', settings, {}, transport=transport))
    assert status == 'waiting' and detail == orchestrator.UNREACHABLE


def test_b3_malformed_part_numbers_never_reach_the_query():
    filters = []

    async def read(tool, args):
        filters.append(args['filter'])
        return []
    asyncio.run(solution_agent._parts(read, ['SHAFT-1500', "X' or Number ne '", ''], 'UsedBy'))
    assert len(filters) == 1 and "SHAFT-1500" in filters[0] and "ne '" not in filters[0]


def test_b5_one_state_path_resolved_from_the_repository_root():
    root = Path(poller.__file__).resolve().parents[2]
    assert poller.state_file({}) == root / 'data' / 'windchill' / 'poller-state.json'
    assert poller.state_file({'WINDCHILL_MCP_STATE_FILE': 'x/s.json'}) == root / 'x' / 's.json'
    absolute = str(root / 'elsewhere.json')
    assert poller.state_file({'WINDCHILL_MCP_STATE_FILE': absolute}) == Path(absolute)
