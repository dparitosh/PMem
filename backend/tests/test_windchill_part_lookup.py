"""Live Windchill part and BOM lookup: read only, bounded, with quantities and plain errors."""
import asyncio

import pytest
from fastapi import HTTPException

from backend.windchill_mcp import contract, part_lookup


def _part(number, view='Design', **extra):
    return {'Number': number, 'Name': number.title(), 'Version': f'A.1 ({view})', 'View': view,
            'State': {'Value': 'RELEASED', 'Display': 'Released'}, 'DefaultUnit': {'Value': 'ea', 'Display': 'each'}, **extra}


def _reader(structure, views=None):
    """Answers part_views and parts_with_links from {(number, view): [(line, quantity, child row)]}."""
    calls = []

    async def read(tool, args):
        calls.append((tool, args))
        assert tool == contract.TOOL_QUERY            # the only tool a lookup may call
        if 'expand' not in args:
            return [_part(n, v) for n, v in (views or structure) if f"'{n}'" in args['filter']]
        return [_part(n, v, Uses=[{'LineNumber': line, 'Quantity': qty, 'Uses': child} for line, qty, child in uses])
                for (n, v), uses in structure.items() if f"Number eq '{n}'" in args['filter'] and f"View eq '{v}'" in args['filter']]
    read.calls = calls
    return read


def test_bom_lists_levels_in_structure_order_with_quantities():
    read = _reader({('TOP', 'Design'): [(20, 4.0, _part('NUT')), (10, 1.0, _part('SUB'))],
                    ('SUB', 'Design'): [(10, 2.0, _part('NUT'))], ('NUT', 'Design'): []})
    result = asyncio.run(part_lookup.bom('TOP', '', read))
    assert [(r['level'], r['parent'], r['partNumber'], r['quantity'], r['unit']) for r in result['results']] == [
        (1, 'TOP', 'SUB', 1.0, 'each'), (2, 'SUB', 'NUT', 2.0, 'each'), (1, 'TOP', 'NUT', 4.0, 'each')]
    assert result['view'] == {'type': 'windchill-bom', 'name': 'Design', 'available': ['Design'], 'truncated': False}


def test_cycle_ends_and_row_limit_is_reported(monkeypatch):
    read = _reader({('A', 'Design'): [(1, 1.0, _part('B'))], ('B', 'Design'): [(1, 1.0, _part('A'))]})
    assert [r['partNumber'] for r in asyncio.run(part_lookup.bom('A', '', read))['results']] == ['B', 'A']
    monkeypatch.setattr(part_lookup, 'MAX_ROWS', 2)
    wide = _reader({('A', 'Design'): [(i, 1.0, _part(f'P{i}')) for i in range(3)]})
    result = asyncio.run(part_lookup.bom('A', '', wide))
    assert result['view']['truncated'] is True and len(result['results']) <= 2


def test_view_is_matched_or_explained():
    read = _reader({('A', 'Manufacturing'): [], ('A', 'Design'): []})
    assert asyncio.run(part_lookup.bom('A', 'manufacturing', read))['view']['name'] == 'Manufacturing'
    with pytest.raises(part_lookup.PartNotFound, match='Available: Manufacturing, Design'):
        asyncio.run(part_lookup.bom('A', 'Service', read))
    with pytest.raises(part_lookup.PartNotFound, match='was not found'):
        asyncio.run(part_lookup.bom('NOPE', '', read))


def test_search_needs_every_word_and_reports_more():
    seen = []

    async def read(tool, args):
        seen.append(args)
        return [_part(f'BRG-{i}') for i in range(args['top'])]
    result = asyncio.run(part_lookup.search('bearing 6206', 2, read))
    assert seen[0]['filter'] == ("(contains(Number,'bearing') or contains(Name,'bearing')) and "
                                 "(contains(Number,'6206') or contains(Name,'6206'))")
    assert len(result['results']) == 2 and result['view']['truncated'] is True
    assert result['results'][0]['status'] == 'Released'


@pytest.mark.parametrize('query', ['', "'", 'a b c d e f'])
def test_unusable_search_is_refused(query):
    with pytest.raises(part_lookup.InvalidLookup):
        asyncio.run(part_lookup.search(query, 5, None))


def test_search_words_cannot_change_the_query():
    with pytest.raises(contract.ContractError):
        contract.parts_containing(["x') or (1 eq 1"])
    with pytest.raises(contract.ContractError):
        contract.part_views("A' or 1 eq 1")


@pytest.mark.parametrize('error,status', [('PartNotFound', 404), ('InvalidLookup', 422), ('settings', 503), ('mcp', 502), ('timeout', 504)])
def test_route_gives_plain_errors(monkeypatch, error, status):
    from backend.agentic_service import change_intelligence_routes as routes
    from backend.windchill_mcp import client, poller
    exc = {'settings': poller.SettingsError('x'), 'mcp': client.WindchillMCPError('secret host'), 'timeout': TimeoutError()}.get(
        error) or getattr(part_lookup, error)('why')

    async def failing(*_args):
        raise exc
    monkeypatch.setattr(part_lookup, 'reader', failing)
    with pytest.raises(HTTPException) as caught:
        asyncio.run(routes.windchill_part_bom('A-1', '', _identity=None))
    assert caught.value.status_code == status and 'secret' not in caught.value.detail


def test_agents_get_read_only_lookup_tools():
    from backend.agentic_service.catalog_loader import extend_catalog
    import json
    from pathlib import Path
    source = json.loads((Path(__file__).parents[1] / 'agentic_service/catalog.json').read_text(encoding='utf-8'))
    catalog = extend_catalog(source)
    tools = {t['id']: t for t in catalog['tools']}
    for name in ('windchill.parts', 'windchill.bom'):
        assert tools[name]['method'] == 'GET' and tools[name]['mutates'] is False
        for agent in ('windchill-parts', 'knowledge-companion'):
            assert name in next(a for a in catalog['agents'] if a['id'] == agent)['tools']
