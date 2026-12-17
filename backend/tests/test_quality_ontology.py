"""Quality records in CEIM (nonconformance, problem report, CAPA), the Windchill quality domain, and QIF on the stack."""
from pathlib import Path

import rdflib

from backend.ceim.contract import CEIMContract, contract
from backend.ontology_service import stack
from backend.windchill_mcp import ontology_refresh

CEIM = rdflib.Namespace(CEIMContract.namespace)
ROOT = Path(__file__).resolve().parents[2]


def _entity(kind, identifier):
    return {'id': f'windchill:{identifier}', 'ceim_type': kind, 'properties': {'external_id': identifier},
            'provenance': {'source_standard': 'windchill', 'source_type': kind, 'source_id': identifier}}


def test_ceim_declares_quality_records_and_their_links():
    graph = rdflib.Graph().parse(ROOT / 'data' / 'ceim' / 'ceim-v0.1.ttl')
    for name in ('QualityRecord', 'Nonconformance', 'ProblemReport', 'CAPA', 'CAPAPlan', 'CorrectiveAction'):
        assert (CEIM[name], rdflib.RDF.type, rdflib.OWL.Class) in graph
    for name in ('Nonconformance', 'ProblemReport', 'CAPA'):
        assert (CEIM[name], rdflib.RDFS.subClassOf, CEIM.QualityRecord) in graph
    for relation in ('CONCERNS', 'RAISED_FROM', 'RESOLVED_BY', 'HAS_PLAN', 'HAS_ACTION', 'HAS_FINDING'):
        assert relation in contract.relationship_types
        assert (CEIM[contract._predicate_name(relation.lower())], rdflib.RDF.type, rdflib.OWL.ObjectProperty) in graph
    assert contract.version == '0.1.0'   # additive: existing mapping packs stay compatible


def test_capa_projection_passes_the_ceim_shapes():
    entities = [_entity('CAPA', '0000010029'), _entity('Nonconformance', 'NC-IM-0001'), _entity('Part', 'SHAFT-1500')]
    report = contract.validate_projection(entities=entities, relationships=[])
    assert report['conforms'] is True


def test_capa_without_external_id_fails_the_shapes():
    entity = _entity('CAPA', '0000010029')
    entity['properties'] = {}
    assert contract.validate_projection(entities=[entity], relationships=[])['conforms'] is False


def test_windchill_quality_types_have_the_quality_domain():
    config = ontology_refresh.load_config()
    for kind in ('Nonconformance', 'ProblemReport', 'CAPA', 'CAPAPlan'):
        assert config['types'][kind]['domain'] == 'quality' and config['types'][kind]['exactMatch'].startswith('ceim:')
    turtle, unassigned = ontology_refresh.build_turtle(config, {'types': {}, 'links': []})
    assert unassigned == []
    assert 'skos:exactMatch ceim:CAPA' in turtle and 'skos:exactMatch ceim:hasPlan' in turtle and 'skos:closeMatch ceim:concerns' in turtle
    rdflib.Graph().parse(data=turtle, format='turtle')


def test_qif_moves_from_not_registered_to_the_standards_layer():
    row = {'ontology_id': 'qif_quality_characteristics_1', 'prefix': 'qif_quality_characteristics', 'name': 'QIF', 'status': 'in_review',
           'created_at': '2026-12-18'}
    standards = {l['id']: l for l in stack.build([row], {})['layers']}['standards']
    assert [o['family'] for o in standards['ontologies']] == ['QIF'] and standards['ontologies'][0]['standard'] == 'ISO 23952'
    assert all(s['name'] != 'QIF' for s in standards['not_registered'])
    empty = {l['id']: l for l in stack.build([], {})['layers']}['standards']
    assert any(s['name'] == 'QIF' for s in empty['not_registered'])
