"""Convert a remote OSLC RDF response into the dictionary shape the client and sync use.

Standard OSLC providers (PLM, ALM and QM tools) answer in RDF/XML or Turtle and
often offer no plain JSON. This keeps discovery and query handling independent
of the provider's representation.
"""
from __future__ import annotations

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, RDFS

OSLC = Namespace('http://open-services.net/ns/core#')
LDP = Namespace('http://www.w3.org/ns/ldp#')
FORMATS = {
    'application/rdf+xml': 'xml', 'application/xml': 'xml', 'text/xml': 'xml',
    'text/turtle': 'turtle', 'application/x-turtle': 'turtle',
    'application/ld+json': 'json-ld', 'application/n-triples': 'nt',
}
ACCEPT = 'application/rdf+xml, text/turtle;q=0.9, application/ld+json;q=0.8, application/json;q=0.5'
MAX_MEMBERS = 5000


def rdf_format(content_type: str) -> str | None:
    return FORMATS.get((content_type or '').split(';', 1)[0].strip().lower())


def _key(graph: Graph, predicate) -> str:
    try:
        prefix, namespace, local = graph.namespace_manager.compute_qname(str(predicate), generate=False)
        return f'{prefix}:{local}' if prefix else str(predicate)
    except (ValueError, KeyError):
        return str(predicate)


def _value(node):
    return node.toPython() if isinstance(node, Literal) else str(node)


def _capability(graph: Graph, node) -> dict:
    capability = {'queryBase': _value(graph.value(node, OSLC.queryBase)) if graph.value(node, OSLC.queryBase) else None,
                  'resourceType': [str(t) for t in graph.objects(node, OSLC.resourceType)]}
    title = graph.value(node, URIRef('http://purl.org/dc/terms/title'))
    if title is not None:
        capability['title'] = str(title)
    shape = graph.value(node, OSLC.resourceShape)
    if shape is not None:
        capability['resourceShape'] = str(shape)
    return capability


def _service(graph: Graph, node) -> dict:
    return {'domain': [str(d) for d in graph.objects(node, OSLC.domain)],
            'queryCapabilities': [_capability(graph, qc) for qc in graph.objects(node, OSLC.queryCapability)]}


def _resource(graph: Graph, node) -> dict:
    record: dict = {'uri': str(node)}
    for predicate, obj in graph.predicate_objects(node):
        key = 'rdf:type' if predicate == RDF.type else _key(graph, predicate)
        value = _value(obj)
        if key in record:
            record[key] = record[key] if isinstance(record[key], list) else [record[key]]
            record[key].append(value)
        else:
            record[key] = value
    return record


def to_payload(body: bytes, content_type: str, base_uri: str) -> dict:
    fmt = rdf_format(content_type)
    if fmt is None:
        raise ValueError(f'Unsupported OSLC representation: {content_type or "none"}')
    graph = Graph()
    graph.parse(data=body, format=fmt, publicID=base_uri)
    payload: dict = {'uri': base_uri}
    providers = []
    for provider in set(graph.objects(None, OSLC.serviceProvider)) | set(graph.subjects(RDF.type, OSLC.ServiceProvider)):
        services = list(graph.objects(provider, OSLC.service))
        entry = {'uri': str(provider)}
        if services:
            entry['services'] = [_service(graph, s) for s in services]
        providers.append(entry)
    if providers:
        payload['serviceProviders'] = providers
    services = set(graph.objects(None, OSLC.service)) | set(graph.subjects(RDF.type, OSLC.Service))
    if services:
        payload['services'] = [_service(graph, s) for s in services]
    members = list(dict.fromkeys(list(graph.objects(None, RDFS.member)) + list(graph.objects(None, LDP.contains))))
    total = next(graph.objects(None, OSLC.totalCount), None)
    if members or total is not None:
        if len(members) > MAX_MEMBERS:
            raise ValueError('Remote OSLC page exceeds the member limit; request a smaller oslc.pageSize')
        payload['members'] = [_resource(graph, m) for m in members]
    next_page = next(graph.objects(None, OSLC.nextPage), None)
    if next_page is not None:
        payload['oslc:nextPage'] = str(next_page)
    if total is not None:
        try:
            payload['oslc:totalCount'] = int(total)
        except (TypeError, ValueError):
            pass
    return payload
