"""Reviewed imports become analytics RDF; unreviewed or ambiguous input does not."""
from contextlib import nullcontext
from unittest.mock import patch

import pytest
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF

from backend.graph_service import import_snapshot as source
from backend.data_pipeline_service.analytics_profiles import validate_profile

D = 'https://eif-dt.example/decision/'
OBJ, VAL = 'http://www.w3.org/2002/07/owl#ObjectProperty', 'http://www.w3.org/2002/07/owl#DatatypeProperty'


def record(iri, kind, **values):
    return {'iri': iri, 'types': [D + kind], 'ontologies': ['dec'], 'publications': ['pub-1'],
            'properties': {'id': iri[-1], 'name': kind, 'import_id': 'one', 'uuid': 'x', **values}}


class Tx:
    def __init__(self, records):
        self.records = records

    def run(self, query, **kwargs):
        if 'properties(n)' in query:
            rows = self.records
        elif 'type(r) AS type' in query:
            rows = [{'source': 'urn:a', 'type': 'HAS_CRITERION', 'target': 'urn:b'}, {'source': 'urn:a', 'type': 'HAS_NOTE', 'target': 'urn:b'},
                    {'source': 'urn:a', 'type': 'HAS_CRITERION', 'target': 'urn:unreviewed'}]
        else:
            rows = [{'iri': D + 'criterion', 'types': [OBJ]}, {'iri': D + 'massKg', 'types': [VAL]}]
        return type('R', (), {'data': lambda self: rows})()

    def commit(self): pass
    def rollback(self): pass


class Driver:
    def __init__(self, tx): self.tx = tx
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def session(self, **k): return self
    def begin_transaction(self, **k): return self.tx


def snapshot(records, identity='import:one', namespace=''):
    with patch.object(source, 'projection_access', return_value=nullcontext()), \
            patch.object(source.publisher, '_driver', return_value=Driver(Tx(records))):
        return source.import_snapshot(identity, namespace)


def test_links_and_values_use_exact_ontology_names_or_keep_the_source_name():
    result = snapshot([record('urn:a', 'DecisionCase', mass_kg=2.5), record('urn:b', 'Criterion', status='not met')])
    graph = Graph().parse(data=result['content'], format='nt')
    a, b = URIRef('urn:a'), URIRef('urn:b')
    assert (a, RDF.type, URIRef(D + 'DecisionCase')) in graph
    assert (a, URIRef(D + 'criterion'), b) in graph
    assert (a, URIRef('urn:pmem:source:has_note'), b) in graph
    assert (b, URIRef('urn:pmem:source:status'), Literal('not met')) in graph
    assert float(graph.value(a, URIRef(D + 'massKg'))) == 2.5
    assert 'urn:unreviewed' not in result['content'] and 'uuid' not in result['content']
    assert result['publication']['publication_id'] == 'pub-1'


@pytest.mark.parametrize('records,identity,namespace,message', [
    ([], 'import:one', '', 'no reviewed ontology links'),
    ([record('urn:a', 'DecisionCase')], 'import:one', 'urn:x', 'no namespace'),
    ([record('urn:a', 'DecisionCase')], "import:one'}", '', 'published import'),
    ([{**record('urn:a', 'DecisionCase'), 'iri': None}], 'import:one', '', 'no stable identity'),
])
def test_unusable_imports_are_rejected(records, identity, namespace, message):
    with pytest.raises(ValueError, match=message):
        snapshot(records, identity, namespace)


def test_a_property_name_used_twice_is_not_guessed():
    found = source._properties([{'iri': 'urn:x#option', 'types': [OBJ]}, {'iri': 'urn:y#option', 'types': [OBJ]}])
    assert source._link_property('HAS_OPTION', found['object']) == 'urn:pmem:source:has_option'


def test_decision_profile_is_valid_and_filtered_counts_are_checked():
    import json
    from pathlib import Path
    path = Path(__file__).resolve().parents[2] / 'config/analytics-profiles/engineering-change-decision.json'
    profile = json.loads(path.read_text(encoding='utf-8'))['profile']
    validate_profile(profile)
    profile['kpis'][2]['where'] = {'property_iri': 'not an iri', 'equals': 'met'}
    with pytest.raises(ValueError):
        validate_profile(profile)
