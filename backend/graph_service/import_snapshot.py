"""Reviewed imported records as bounded RDF, so one approved load feeds graph and analytics.

Only records with a published Semantic Bridge class link are included. A link or
value uses the ontology's own property when its name matches exactly; otherwise
it keeps a source name under ``urn:pmem:source:``. Nothing is written.
"""
import hashlib
import re

from rdflib import Graph, Literal, URIRef
from rdflib.namespace import DCTERMS, OWL, RDF, RDFS

from backend.eif_platform.graph_access import projection_access
from .neo4j_publisher import publisher

IMPORT_PREFIX = 'import:'
SOURCE = 'urn:pmem:source:'
MAX_RECORDS = 10000
MAX_LINKS = 100000
# Importer bookkeeping and generated identity, not business values.
INTERNAL = frozenset({
    'id', 'iri', 'uuid', 'name', 'import_id', 'import_row_key', 'entity_type', 'element_type', 'source_element_name',
    'ref_ids', 'ontology_prefix', 'source_ontology', 'source_filename', 'identity_origin', 'source_id',
})
MAPPED = ("MATCH (p:DepoBridgePublication)-[:RECORDED_MAPPING]->(e:DepoBridgeMapping {target_ontology_type:'Class'}) "
          "WHERE p.receipt IS NOT NULL ")


def _publication(identifiers):
    ids = sorted(set(identifiers))
    return ids[0] if len(ids) == 1 else 'bridge-publications-' + hashlib.sha256('|'.join(ids).encode()).hexdigest()


def import_scopes(rows):
    found = rows(MAPPED + "MATCH (e)-[:SOURCE]->(n) RETURN e.import_id AS import_id,head(collect(n.source_filename)) AS filename,"
                 "collect(DISTINCT p.publication_id) AS publications,count(DISTINCT n) AS records ORDER BY import_id LIMIT 201")
    return [{'ontology_id': IMPORT_PREFIX + row['import_id'], 'publication_id': _publication(row['publications']),
             'name': f"Imported records: {row['filename'] or row['import_id']} ({row['records']})"} for row in found]


def _key(name):
    return re.sub(r'[^a-z0-9]', '', str(name).lower())


def _properties(rows):
    """Exact property names of the linked ontologies; a name used twice is not chosen."""
    found = {'object': {}, 'value': {}}
    for row in rows:
        types = set(row['types'] or [])
        group = 'object' if str(OWL.ObjectProperty) in types else 'value' if str(OWL.DatatypeProperty) in types else None
        if group:
            found[group].setdefault(_key(re.split(r'[#/]', row['iri'])[-1]), set()).add(row['iri'])
    return {group: {key: next(iter(iris)) for key, iris in names.items() if len(iris) == 1} for group, names in found.items()}


def _link_property(name, known):
    key = _key(name)
    return known.get(key) or (known.get(key[3:]) if str(name).lower().startswith('has_') else None) or SOURCE + str(name).lower()


def import_snapshot(identity, namespace=''):
    task = identity[len(IMPORT_PREFIX):]
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', task):
        raise ValueError('Select a published import')
    if namespace:
        raise ValueError('An imported file has no namespace partition; leave it blank')
    with projection_access(), publisher._driver() as driver, driver.session(database=publisher.database) as session:
        tx = session.begin_transaction(timeout=25)
        try:
            records = tx.run(MAPPED + "AND e.import_id=$id MATCH (e)-[:SOURCE]->(n {import_id:$id}) MATCH (e)-[:TARGET]->(c) "
                             "RETURN n.iri AS iri,properties(n) AS properties,collect(DISTINCT c.iri) AS types,"
                             "collect(DISTINCT e.ontology_id) AS ontologies,collect(DISTINCT p.publication_id) AS publications "
                             "ORDER BY iri LIMIT 10001", id=task).data()
            if not records:
                raise ValueError('This import has no reviewed ontology links; publish its mappings first')
            if len(records) > MAX_RECORDS:
                raise ValueError('Import exceeds 10000 records; load it in smaller files')
            if any(not row['iri'] for row in records):
                raise ValueError('An imported record has no stable identity; load the file again')
            ontologies = sorted({item for row in records for item in row['ontologies']})
            links = tx.run("MATCH (a {import_id:$id})-[r]->(b {import_id:$id}) "
                           "WHERE NOT type(r) IN ['INSTANCE_OF','SEMANTICALLY_MAPPED_TO','SOURCE','TARGET'] "
                           "AND a.iri IS NOT NULL AND b.iri IS NOT NULL "
                           "RETURN DISTINCT a.iri AS source,type(r) AS type,b.iri AS target ORDER BY source,type,target LIMIT 100001", id=task).data()
            if len(links) > MAX_LINKS:
                raise ValueError('Import exceeds 100000 links; load it in smaller files')
            known = _properties(tx.run("MATCH (n:OntologyResource) WHERE n.ontology_id IN $ids AND n.kind='property' "
                                       "RETURN n.iri AS iri,n.rdf_types AS types", ids=ontologies).data())
            tx.commit()
        except BaseException:
            tx.rollback()
            raise
    graph = Graph()
    included = {row['iri'] for row in records}
    for row in records:
        subject, values = URIRef(row['iri']), row['properties']
        graph.add((subject, RDF.type, OWL.NamedIndividual))
        for iri in row['types']:
            graph.add((subject, RDF.type, URIRef(iri)))
        graph.add((subject, RDFS.label, Literal(str(values.get('name') or values.get('id') or row['iri']))))
        graph.add((subject, DCTERMS.identifier, Literal(str(values.get('source_id') or values.get('id') or row['iri']))))
        for name, value in values.items():
            if name in INTERNAL or value is None or value == '':
                continue
            predicate = URIRef(known['value'].get(_key(name)) or SOURCE + re.sub(r'[^A-Za-z0-9_.-]', '_', name))
            for item in value if isinstance(value, (list, tuple)) else [value]:
                graph.add((subject, predicate, Literal(item)))
    for link in links:
        if link['source'] in included and link['target'] in included:
            graph.add((URIRef(link['source']), URIRef(_link_property(link['type'], known['object'])), URIRef(link['target'])))
    content = graph.serialize(format='nt', encoding='utf-8')
    if len(graph) > 250000 or len(content) > 25 * 1024 * 1024:
        raise ValueError('Import exceeds the snapshot limit; load it in smaller files')
    return {'content': content.decode(), 'format': 'nt', 'ontology_id': identity, 'namespace': '',
            'publication': {'publication_id': _publication(item for row in records for item in row['publications']), 'artifact_sha256': None},
            'triples': len(graph),
            'scope': 'Imported records with a reviewed ontology class. Links and values use the ontology property of the same name, otherwise the source name.'}
