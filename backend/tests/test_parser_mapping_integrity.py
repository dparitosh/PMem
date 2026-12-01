import unittest
from rdflib import Graph, Namespace, RDF, RDFS, Literal
from rdflib.namespace import OWL
from backend.Services.ontology_mapping_service import OntologyMappingService as Service, EntityMapping


class ParserMappingIntegrityTests(unittest.TestCase):
    def test_alignment_updates_references_and_preserves_unmapped_and_literals(self):
        source = '''@prefix ex: <http://source/> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
ex:Part a owl:Class . ex:Unmapped a owl:Class .
ex:Child rdfs:subClassOf ex:Part ; rdfs:label "ex:Part" .'''
        result = Graph().parse(data=Service.align_owl_namespaces(source, 'http://source/', 'http://target/',
                              [EntityMapping('Part', 'Component', .9, 'test')]), format='turtle')
        src, target = Namespace('http://source/'), Namespace('http://target/')
        self.assertIn((src.Child, RDFS.subClassOf, target.Component), result)
        self.assertIn((src.Unmapped, RDF.type, OWL.Class), result)
        self.assertIn((src.Child, RDFS.label, Literal('ex:Part')), result)
        self.assertFalse(list(result.triples((None, OWL.equivalentClass, None))))

    def test_constraint_conflicts_and_input_immutability(self):
        target = {'cardinality_bounds': {'p': {'min': 0, 'max': 1}}, 'unique_constraints': ['id']}
        with self.assertRaises(ValueError):
            Service.merge_constraints({'cardinality_bounds': {'p': {'min': 2}}}, target)
        result = Service.merge_constraints({'unique_constraints': ['name']}, target)
        self.assertEqual(target['unique_constraints'], ['id'])
        result['cardinality_bounds']['p']['min'] = 9
        self.assertEqual(target['cardinality_bounds']['p']['min'], 0)
