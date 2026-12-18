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
        if tool == contract.TOOL_INVOKE_ACTION:
            raise RuntimeError('GetPartStructure unavailable')  # these tests cover the level-by-level fallback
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
    assert {'SHAFT-1500:B', 'ASM-ROT-1500:B', 'IM-1500:B', 'OP-020'} <= ids   # one node per revision
    links = {(r['source_type'], r['source_id'], r['target_id']) for r in result['relationships']}
    assert ('AffectedObject', '00008', 'SHAFT-1500:B') in links and ('AffectedObject', '00008', 'OP-020') in links
    assert ('PartUse', 'ASM-ROT-1500:B', 'SHAFT-1500:B') in links and ('PartUse', 'IM-1500:B', 'ASM-ROT-1500:B') in links
    assert all(tool == 'wc_query' for tool, _ in calls) and not result['truncated']


def test_whole_structure_is_read_in_batches():
    calls = []
    result = asyncio.run(bom_sync.collect('00008', AFFECTED, _reader(calls), bom_sync.BomLimits(batch=2)))
    ids = {e['source_id'] for e in result['entities']}
    assert 'IM-1500:B' in ids and not any(e['attributes'].get('view') == 'Manufacturing' for e in result['entities'] if e['source_type'] == 'Part')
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
    assert {r['relationship'] for r in links} == {'HAS_PART', 'IMPACTS', 'DERIVED_FROM'}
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


def _line(link_id, part, *children):
    return {'PartUseId': f'OR:wt.part.WTPartUsageLink:{link_id}', 'Part': part, 'Components': list(children),
            'PartUse': {'ID': f'OR:wt.part.WTPartUsageLink:{link_id}', 'LineNumber': 10, 'Quantity': 2.0}}


def test_down_structure_is_one_getpartstructure_call_and_up_stays_level_by_level():
    """Down is read with one GetPartStructure call per affected part (shape checked live on HS-101000, 2026-12-18)."""
    calls = []
    tree = {'PartId': 'OR:wt.part.WTPart:1', 'PartNumber': 'IM-1500', 'Components': [
        _line(1, _part('ASM-ROT-1500', 'B.3'), _line(2, _part('SHAFT-1500', 'B.2')), _line(3, _part('BRG-6206-CN', 'A.2')))]}

    async def read(tool, args):
        calls.append((tool, args))
        if tool == contract.TOOL_INVOKE_ACTION:
            assert 'GetPartStructure' in args['path'] and "Parts('OR:wt.part.WTPart:1')" in args['path']
            return [tree]
        assert args['expand'] == 'UsedBy'   # no level-by-level read down
        return [_part(n, 'A.1') for n in args['filter'].split("'")[1:-2:2]]

    affected = [{'ID': 'OR:wt.part.WTPart:1', 'Number': 'IM-1500', 'Version': 'B.2 (Design)', 'ObjectType': 'Part'}]
    result = asyncio.run(bom_sync.collect('00008', affected, read, bom_sync.BomLimits()))
    links = {(r['source_id'], r['target_id'], r['source_key']) for r in result['relationships'] if r['source_type'] == 'PartUse'}
    assert links == {('IM-1500:B', 'ASM-ROT-1500:B', 'usage:OR:wt.part.WTPartUsageLink:1'),
                     ('ASM-ROT-1500:B', 'SHAFT-1500:B', 'usage:OR:wt.part.WTPartUsageLink:2'),
                     ('ASM-ROT-1500:B', 'BRG-6206-CN:A', 'usage:OR:wt.part.WTPartUsageLink:3')}
    assert sum(tool == contract.TOOL_INVOKE_ACTION for tool, _ in calls) == 1
    shaft = next(e for e in result['entities'] if e['source_id'] == 'SHAFT-1500:B')
    assert shaft['attributes']['revision'] == 'B.2 (Design)' and shaft['attributes']['view'] == 'Design'


def test_a_getpartstructure_root_item_is_read_as_one_row():
    from backend.windchill_mcp import event_sync
    import json
    result = {'content': [{'type': 'text', 'text': json.dumps({'PartNumber': 'HS-101000', 'Components': []})}]}
    assert event_sync.rows_from_result(result) == [{'PartNumber': 'HS-101000', 'Components': []}]


def test_bom_links_carry_quantity_and_line_number_into_the_graph():
    affected = [*AFFECTED, {'ID': 'OR:wt.part.WTPart:7', 'Number': 'ASM-ROT-1500', 'Version': 'B.3 (Design)', 'ObjectType': 'Part'}]
    result = asyncio.run(bom_sync.collect('00008', affected, _reader([]), bom_sync.BomLimits()))
    use = next(r for r in result['relationships'] if (r['source_id'], r['target_id']) == ('ASM-ROT-1500:B', 'SHAFT-1500:B'))
    assert use['attributes'] == {'quantity': 1.0, 'line_number': 10}   # kept although the where-used read also found it
    edge = ceim.normalize_relationship(standard='windchill', record=dict(use))
    assert edge['properties'] == {'quantity': 1.0, 'line_number': 10}
    affected = next(r for r in result['relationships'] if r['source_type'] == 'AffectedObject')
    assert 'properties' not in ceim.normalize_relationship(standard='windchill', record=dict(affected))
    change = {'source_type': 'ChangeRequest', 'source_id': '00008', 'attributes': {'name': 'Shaft fix', 'state': 'OPEN'}}
    entities = [ceim.normalize_entity(standard='windchill', record=dict(r)) for r in [change, *result['entities']]]
    links = [ceim.normalize_relationship(standard='windchill', record=dict(r)) for r in result['relationships']]
    turtle = ceim.turtle_projection(entities=entities, relationships=links)
    assert 'quantity' in turtle and ('lineNumber' in turtle or 'line_number' in turtle)
    report = ceim.validate_projection(entities=entities, relationships=links)
    assert report.get('conforms', report.get('valid')) is True


def test_where_used_follows_only_the_affected_revision():
    """Live 2026-12-18: Parts for SHAFT-1500 in Design returns B.2, C.1 and D.1, each the latest iteration."""
    def reader(read_calls):
        async def read(tool, args):
            if tool == contract.TOOL_INVOKE_ACTION:
                return [{'PartNumber': 'SHAFT-1500', 'Components': []}]
            numbers = args['filter'].split("'")[1:-2:2]
            rows = []
            for n in numbers:
                if n == 'SHAFT-1500':
                    rows += [_part('SHAFT-1500', 'B.2', UsedBy=[_part('ASM-ROT-1500', 'B.3')]),
                             _part('SHAFT-1500', 'C.1', UsedBy=[_part('ASM-NEW-1500', 'C.1')])]
                else:
                    rows.append(_part(n, 'A.1'))
            return rows
        return read
    result = asyncio.run(bom_sync.collect('00008', AFFECTED, reader([]), bom_sync.BomLimits()))
    ids = {e['source_id'] for e in result['entities']}
    assert 'ASM-ROT-1500:B' in ids and not any(i.startswith('ASM-NEW-1500') for i in ids)
    history = {(r['source_id'], r['target_id']) for r in result['relationships'] if r['source_type'] == 'Revision'}
    assert ('SHAFT-1500:C', 'SHAFT-1500:B') in history   # C.1 is recorded as the revision after B, with no BOM of its own


def test_revision_ids_and_order():
    assert bom_sync.part_id('SHAFT-1500', 'B.2 (Design)') == 'SHAFT-1500:B' and bom_sync.part_id('X-1', '') == 'X-1'
    assert sorted(['B', 'AA', 'A', 'Z'], key=bom_sync._revision_order) == ['A', 'B', 'Z', 'AA']
