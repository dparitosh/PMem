import json

import pytest

from backend.ingestion_service.profiles import SourceProfileStore
from backend.ingestion_service.record_mapping import map_file
from backend.ingestion_service.tracked_import import resolve_source_mapping
from backend.Services.import_file_types import FileType
from backend.Services.unified_data_import import DataTransformer, FileParser

JSON = json.dumps({'decisionCase': {
    'id': 'D-1', 'name': 'Bearing fit', 'change': '00017',
    'criterion': [{'id': 'C-1', 'name': 'Evidence', 'met': 'no'}, {'id': 'C-2', 'name': 'Option', 'met': 'yes'}],
    'option': [{'id': 'O-1', 'name': 'Rework', 'criterion_ids': ['C-1', 'C-2']}],
}}).encode()
XML = b'''<record xmlns="urn:example"><decisionCase id="D-1" change="00017"><name>Bearing fit</name>
<criterion id="C-1" met="no"><name>Evidence</name></criterion><criterion id="C-2" met="yes"><name>Option</name></criterion>
<option id="O-1"><name>Rework</name><criterion_ids>C-1</criterion_ids><criterion_ids>C-2</criterion_ids></option>
</decisionCase></record>'''


def _links(result):
    return {(r['from_props']['id'], r['type'], r['to_props']['id']) for r in result['relationships']}


def test_json_and_xml_give_the_same_records_and_links():
    from_json, from_xml = map_file('a.json', JSON), map_file('a.xml', XML)
    by_id = lambda result: {row['id']: row for row in result['rows']}
    assert by_id(from_json) == by_id(from_xml)
    assert by_id(from_json)['D-1'] == {
        'id': 'D-1', 'import_row_key': 'D-1', 'entity_type': 'DecisionCase', 'source_element_name': 'DecisionCase',
        'name': 'Bearing fit', 'change': '00017'}
    assert _links(from_json) == _links(from_xml) == {
        ('D-1', 'has_criterion', 'C-1'), ('D-1', 'has_criterion', 'C-2'), ('D-1', 'has_option', 'O-1'),
        ('O-1', 'criterion', 'C-1'), ('O-1', 'criterion', 'C-2')}
    # One detected mapping reads the other format too.
    assert by_id(map_file('a.xml', XML, from_json['mapping'])) == by_id(from_json)


def test_flat_list_uses_declared_types_and_references():
    result = map_file('a.json', json.dumps([
        {'id': 'a', 'entity_type': 'DecisionCase', 'ref_ids': ['b']}, {'id': 'b', 'entity_type': 'Criterion'}]).encode())
    assert [row['entity_type'] for row in result['rows']] == ['DecisionCase', 'Criterion']
    assert _links(result) == {('a', 'references', 'b')}


def test_same_number_in_two_types_stays_two_records():
    result = map_file('a.json', b'{"parts":[{"id":1,"tests":[{"id":1,"result":"pass"}]}]}')
    assert [row['id'] for row in result['rows']] == ['Part:1', 'Test:1']
    assert _links(result) == {('Part:1', 'has_test', 'Test:1')}


def test_conflicting_identifier_stops_and_missing_target_is_reported():
    with pytest.raises(ValueError, match='two different records'):
        map_file('a.json', b'[{"id":"a","v":1},{"id":"a","v":2}]')
    mapping = {'records': [{'entity': 'Part', 'identifier': 'id', 'links': [{'type': 'uses', 'path': 'uses'}]}]}
    result = map_file('a.json', b'[{"id":"a","uses":"zz"}]', mapping)
    assert result['relationships'] == []
    assert result['unresolved'] == [{'from': 'a', 'type': 'uses', 'to': 'zz', 'reason': 'not found'}]


@pytest.mark.parametrize('mapping', [
    {'records': []}, {'records': [{'entity': 'Bad name'}]},
    {'records': [{'entity': 'Part', 'properties': {'x': 'import_id'}}]},
    {'records': [{'entity': 'Part', 'links': [{'type': 'a`]-(x)', 'path': 'x'}]}]}])
def test_invalid_mappings_are_rejected(mapping, tmp_path):
    with pytest.raises(ValueError):
        SourceProfileStore(root=tmp_path).save({'profile_id': 'bad', 'mapping': mapping})


def test_unsafe_or_empty_sources_are_rejected():
    with pytest.raises(Exception):
        map_file('a.xml', b'<!DOCTYPE a [<!ENTITY x "y">]><a id="1">&x;</a>')
    with pytest.raises(ValueError, match='identifier'):
        map_file('a.json', b'{"title":"no identity"}')


def test_importer_uses_the_mapping_and_existing_link_writer():
    selected = resolve_source_mapping('detect', 'a.xml', XML)
    rows, stats = FileParser.parse(XML, FileType.XML, {'source_mapping': selected})
    assert 'error' not in stats
    assert stats['relationships_found'] == len(stats['_xmi_relationships']) == 5
    assert {node['label'] for node in DataTransformer.auto_detect_schema(rows)['nodes']} == {'DecisionCase', 'Criterion', 'Option'}


def test_standard_xml_keeps_its_own_parser():
    with pytest.raises(ValueError, match='plmxml'):
        resolve_source_mapping('detect', 'a.xml', b'<PLMXML xmlns="http://www.plmxml.org/Schemas/PLMXMLSchema"/>')


def test_saved_mapping_feeds_the_ontology_draft(tmp_path, monkeypatch):
    for name in ('EIF_DATABASE_URL', 'DATABASE_URL'):
        monkeypatch.delenv(name, raising=False)
    store = SourceProfileStore(root=tmp_path)
    profile = store.save({'profile_id': 'cases', 'mapping': map_file('a.json', JSON)['mapping']})
    result = store.normalize_batch(profile=profile, filename='a.xml', content=XML)
    assert {item['type'] for item in result['entities']} == {'DecisionCase', 'Criterion', 'Option'}
    assert {'source_id': 'D-1', 'target_id': 'O-1', 'type': 'has_option'} in result['relationships']


def _task(tmp_path):
    selected = resolve_source_mapping('detect', 'a.json', JSON)
    rows, stats = FileParser.parse(JSON, FileType.JSON, {'source_mapping': selected})
    links = stats.pop('_xmi_relationships')
    return {'task_id': 't-1', 'file_type': 'json', 'filename': 'a.json', 'parsed_rows': rows, 'stats': stats,
            '_xmi_relationships': links, 'commit_metrics': {}}, DataTransformer.auto_detect_schema(rows)


def test_load_writes_every_named_link_and_refuses_changed_ones(tmp_path, monkeypatch):
    from backend.Services import unified_data_import as importer
    service, calls = importer.UnifiedDataImportService, []

    def execute(queries, params=None, **_kwargs):
        calls.append((queries[0], params))
        return {'queries_executed': 1, 'matched_rows': len(params or []), 'nodes_created': len(params or []), 'errors': []}

    monkeypatch.setattr(importer.Neo4jImporter, 'execute_cypher', staticmethod(execute))
    monkeypatch.setattr(importer.Neo4jImporter, 'validate_indexes_and_constraints', staticmethod(lambda *a, **k: {}))
    monkeypatch.setattr(service, 'TASK_STORE_DIR', tmp_path)
    monkeypatch.setattr(service, '_update_commit_state', classmethod(lambda cls, *a, **k: None))
    monkeypatch.setattr(service, '_load_ontology_class_lookup', classmethod(lambda cls, *a, **k: {}))
    task, schema = _task(tmp_path)
    service._commit_sync('t-1', task, schema)
    edges = {(p['from_id'], p['to_id']) for query, params in calls if 'MERGE (a)-[rel:`HAS_CRITERION`]' in query for p in params}
    assert edges == {('D-1', 'C-1'), ('D-1', 'C-2')}
    assert any('MATCH (a:`Option`' in query and 'rel:`CRITERION`' in query for query, _ in calls)

    task, schema = _task(tmp_path)
    task['_xmi_relationships'].pop()
    with pytest.raises(ValueError, match='differ from the reviewed import'):
        service._commit_sync('t-1', task, schema)
