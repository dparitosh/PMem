import asyncio
import json

import httpx
import pytest
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF, OWL

from backend.windchill_mcp import event_sync, ontology_refresh
from backend.windchill_mcp.poller import Settings

RECORDS = {'entities': [
    {'source_type': 'ChangeRequest', 'source_id': '10027', 'attributes': {'name': 'x', 'state': 'AI_PENDING'}},
    {'source_type': 'Part', 'source_id': 'SHAFT-1500', 'attributes': {'name': 'Shaft', 'part_number': 'SHAFT-1500', 'colour': 'grey'}},
    {'source_type': 'Fixture', 'source_id': 'FX-1', 'attributes': {}}],
    'relationships': [{'source_type': 'AffectedObject', 'source_id': '10027', 'target_id': 'SHAFT-1500'},
                      {'source_type': 'PartUse', 'source_id': 'a', 'target_id': 'b'}]}
WC = 'http://IAE-depo.com/windchill-odata#'


def settings():
    return Settings(mcp_url='https://wc.eif-dt.example/mcp', apim_key='', data_base='', source_id='s', event_token='t',
                    numbers_file=None, interval_seconds=60, ontology_token='write-token', ontology_refresh_enabled=True)


def test_every_concept_gets_its_configured_domain_and_unmapped_ones_are_marked():
    turtle, unassigned = ontology_refresh.build_turtle(ontology_refresh.load_config(), event_sync.concepts(RECORDS))
    graph = Graph().parse(data=turtle, format='turtle')
    subject = URIRef('http://purl.org/dc/elements/1.1/subject')
    assert 'CEIM decision' in str(graph.value(URIRef(WC + 'ChangeRequest'), subject))
    assert 'AP242' in str(graph.value(URIRef(WC + 'Part'), subject))
    assert 'AP242' in str(graph.value(URIRef(WC + 'usesPart'), subject))
    assert (URIRef(WC + 'affectsObject'), RDF.type, OWL.ObjectProperty) in graph
    assert (URIRef(WC + 'PartVersion'), RDF.type, OWL.Class) in graph          # kept although not in the data
    assert 'not mapped' in str(graph.value(URIRef(WC + 'Fixture'), subject))
    assert unassigned == ['Fixture', 'Part.colour']


def test_a_type_without_a_known_domain_in_the_config_is_refused(tmp_path):
    config = json.loads(ontology_refresh.DEFAULT_CONFIG.read_text(encoding='utf-8'))
    config['types']['Part']['domain'] = 'finance'
    path = tmp_path / 'c.json'
    path.write_text(json.dumps(config), encoding='utf-8')
    with pytest.raises(ValueError, match='domain'):
        ontology_refresh.load_config(path)


def test_refresh_backfills_once_runs_the_import_checks_and_registers_only_on_change():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path.endswith('/register'):
            assert b'name="prefix"' in request.content and b'windchill_ap242_product_alignment' in request.content
            return httpx.Response(201, json={'ontology_id': f'windchill_ap242_product_alignment_{len(calls)}'})
        return httpx.Response(200, json={'ok': True})

    mapped = []

    async def map_changes(numbers, headers):
        mapped.append(numbers)
        return [event_sync.SubmitResult(n, 'mapped', concepts=event_sync.concepts(RECORDS)) for n in numbers]

    state, transport = {'changes': {'10027': {}, '10026': {}}}, httpx.MockTransport(handler)
    first = asyncio.run(ontology_refresh.refresh(settings(), state, {}, map_changes=map_changes, transport=transport))
    assert first.startswith('new draft') and mapped == [['10026', '10027']]
    assert calls == ['/api/v1/ontologies/policies/evaluate', '/api/v1/ontologies/quality-gate', '/api/v1/ontologies/register']
    assert asyncio.run(ontology_refresh.refresh(settings(), state, {}, map_changes=map_changes, transport=transport)) == 'up to date'
    assert len(mapped) == 1 and len(calls) == 3
    ontology_refresh.remember(state, [event_sync.SubmitResult('10030', 'accepted', concepts={
        'types': {'Document': ['name', 'revision']}, 'links': []})])
    assert asyncio.run(ontology_refresh.refresh(settings(), state, {}, map_changes=map_changes, transport=transport)).startswith('new draft')
    assert len(calls) == 6
