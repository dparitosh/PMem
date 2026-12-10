"""Windchill parts and BOM into CEIM records: read only, bounded, and valid against the Windchill mapping pack."""
import asyncio

import pytest

from backend.ceim.contract import contract as ceim
from backend.windchill_mcp import bom_sync, contract, poller


def _part(number, version, view='Design', state='RELEASED', **links):
    return {'ID': f'OR:wt.part.WTPart:{abs(hash(number + view)) % 10**6}', 'Number': number, 'Name': number.title(),
            'Version': f'{version} ({view})', 'View': view, 'State': {'Value': state}, **links}


def _use(link_id, part, key='Uses'):
    return {'ID': f'OR:wt.part.WTPartUsageLink:{link_id}', 'Quantity': 1.0, 'LineNumber': 10, key: part}


# Live structure read from Windchill on 2026-12-09: IM-1500 > ASM-ROT-1500 > SHAFT-1500, BRG-6206-CN, HOUS-1500.
DOWN = {
    'IM-1500': _part('IM-1500', 'B.2', Uses=[_use(1, _part('ASM-ROT-1500', 'B.3'))]),
    'ASM-ROT-1500': _part('ASM-ROT-1500', 'B.3', Uses=[_use(2, _part('SHAFT-1500', 'B.2')), _use(3, _part('BRG-6206-CN', 'A.2')),
                                                      _use(4, _part('HOUS-1500', 'B.1'))]),
}
UP = {
    'SHAFT-1500': _part('SHAFT-1500', 'B.2', UsedBy=[_part('ASM-ROT-1500', 'B.3'), _part('ASM-ROT-1500', 'B.4', 'Manufacturing')]),
    'ASM-ROT-1500': _part('ASM-ROT-1500', 'B.3', UsedBy=[_part('IM-1500', 'B.2')]),
}
AFFECTED = [{'ID': 'OR:wt.doc.WTDocument:339638', 'Number': 'OP-020', 'Name': 'Finish grind bearing seat', 'Version': 'B.1', 'ObjectType': 'Document'},
            {'ID': 'OR:wt.part.WTPart:340099', 'Number': 'SHAFT-1500', 'Name': 'Rotor Shaft', 'Version': 'B.2 (Design)', 'ObjectType': 'Part'}]


def _reader(calls):
    async def read(tool, args):
        calls.append((tool, args))
        assert tool == 'wc_query' and args['domain'] == 'ProdMgmt' and args['entity_set'] == 'Parts'
        numbers = args['filter'].split("'")[1:-2:2]
        table = DOWN if args['expand'].startswith('Uses') else UP
        return [table.get(n) or _part(n, 'A.1') for n in numbers]
    return read


def test_part_query_is_read_only_and_validated():
    tool, args = contract.part_with_links('SHAFT-1500', 'Design', 'up')
    assert tool == 'wc_query' and args['filter'] == "Number eq 'SHAFT-1500' and View eq 'Design'" and args['expand'] == 'UsedBy'
    with pytest.raises(contract.ContractError):
        contract.part_with_links('SHAFT-1500', "Design' or 1 eq 1", 'down')
    with pytest.raises(contract.ContractError):
        contract.part_with_links('SHAFT-1500', 'Design', 'sideways')


def test_collect_builds_where_used_chain_and_affected_links():
    calls = []
    result = asyncio.run(bom_sync.collect('00008', AFFECTED, _reader(calls), bom_sync.BomLimits()))
    ids = {e['source_id'] for e in result['entities']}
    assert {'SHAFT-1500', 'ASM-ROT-1500', 'IM-1500', 'OP-020'} <= ids
    links = {(r['source_type'], r['source_id'], r['target_id']) for r in result['relationships']}
    assert ('AffectedObject', '00008', 'SHAFT-1500') in links and ('AffectedObject', '00008', 'OP-020') in links
    assert ('PartUse', 'ASM-ROT-1500', 'SHAFT-1500') in links and ('PartUse', 'IM-1500', 'ASM-ROT-1500') in links
    assert all(tool == 'wc_query' for tool, _ in calls) and not result['truncated']


def test_whole_structure_is_read_in_batches():
    calls = []
    result = asyncio.run(bom_sync.collect('00008', AFFECTED, _reader(calls), bom_sync.BomLimits(batch=2)))
    ids = {e['source_id'] for e in result['entities']}
    assert 'IM-1500' in ids and not any(e['attributes'].get('view') == 'Manufacturing' for e in result['entities'] if e['source_type'] == 'Part')
    assert all(args['filter'].count('Number eq') <= 2 for _, args in calls)
    small = asyncio.run(bom_sync.collect('00008', AFFECTED, _reader([]), bom_sync.BomLimits(max_parts=2)))
    assert sum(e['source_type'] == 'Part' for e in small['entities']) == 2 and small['truncated']


def test_batch_query_is_validated():
    tool, args = contract.parts_with_links(['A-1', 'B-2', 'A-1'], 'Design', 'down')
    assert args['filter'] == "(Number eq 'A-1' or Number eq 'B-2') and View eq 'Design'"
    with pytest.raises(contract.ContractError):
        contract.parts_with_links([], 'Design', 'down')
    with pytest.raises(contract.ContractError):
        contract.parts_with_links(["A' or 1 eq 1"], 'Design', 'down')


def test_records_pass_the_windchill_mapping_and_graph_validation():
    result = asyncio.run(bom_sync.collect('00008', AFFECTED, _reader([]), bom_sync.BomLimits()))
    change = {'source_type': 'ChangeRequest', 'source_id': '00008', 'attributes': {'name': 'Shaft fix', 'state': 'OPEN'}}
    entities = [ceim.normalize_entity(standard='windchill', record=dict(r)) for r in [change, *result['entities']]]
    links = [ceim.normalize_relationship(standard='windchill', record=dict(r)) for r in result['relationships']]
    assert {e['ceim_type'] for e in entities} == {'Change', 'Part', 'Document'}
    assert {r['relationship'] for r in links} == {'HAS_PART', 'IMPACTS'}
    report = ceim.validate_projection(entities=entities, relationships=links)
    assert report.get('conforms', report.get('valid')) is True


def test_settings_default_off_and_validate(tmp_path):
    env = {'WINDCHILL_MCP_ENABLED': 'true', 'WINDCHILL_MCP_URL': 'https://example.test/mcp', 'EIF_PLM_SOURCE_ID': 'windchill-prod',
           'SPEED_EVENT_TOKEN': 'event-t', 'WINDCHILL_MCP_STATE_FILE': str(tmp_path / 's.json')}
    assert poller.Settings.from_env(env).bom_limits is None
    assert poller.Settings.from_env({**env, 'WINDCHILL_BOM_ENABLED': 'true'}).bom_limits == bom_sync.BomLimits()
    for bad in ({'WINDCHILL_BOM_ENABLED': 'yes'},):
        with pytest.raises(poller.SettingsError):
            poller.Settings.from_env({**env, **bad})


def test_event_carries_structure_and_digest(monkeypatch):
    from backend.windchill_mcp import event_sync

    async def fake_collect(number, affected, read_rows, limits):
        return await real_collect(number, affected, _reader([]), limits)
    real_collect = bom_sync.collect
    monkeypatch.setattr(bom_sync, 'collect', fake_collect)
    row = {'Number': '00008', 'ID': 'OR:wt.change2.WTChangeRequest2:340727', 'VersionID': 'x:340726', 'Name': 'Shaft fix',
           'State': {'Value': 'OPEN'}, 'AffectedObjects': AFFECTED}
    body = event_sync.change_to_event(row, occurred_at='2026-12-09T00:00:00Z')
    first = asyncio.run(event_sync._attach_structure(body, '00008', row, 'https://example.test/mcp', {}, None, bom_sync.BomLimits()))
    again = asyncio.run(event_sync._attach_structure(body, '00008', row, 'https://example.test/mcp', {}, None, bom_sync.BomLimits()))
    assert first['event_id'] == again['event_id'] and first['event_id'].startswith('00008-v340726-b')
    assert first['records']['entities'][0]['source_type'] == 'ChangeRequest'
    assert any(r['source_type'] == 'PartUse' for r in first['records']['relationships'])
