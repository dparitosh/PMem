"""OSLC Core layout, ETags, RDF errors and strict oslc.where."""
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from rdflib import Graph, Namespace, URIRef
from rdflib.namespace import RDF

from backend.oslc_service.representation import rdf_graph, represent

OSLC = Namespace('http://open-services.net/ns/core#')


def provider_payload():
    return {'uri': 'https://eif-dt.example/oslc/providers/eif', 'type': 'oslc:ServiceProvider', 'title': 'EIF',
            'services': [{'domain': 'http://open-services.net/ns/cm#', 'queryCapabilities': [
                {'resourceType': 'change-requests', 'resourceTypeUri': 'http://open-services.net/ns/cm#ChangeRequest',
                 'queryBase': 'https://eif-dt.example/oslc/query/change-requests'}]}],
            'queryCapabilities': [{'resourceType': 'resources', 'queryBase': 'https://eif-dt.example/oslc/query/resources'}],
            'resourceShapes': ['https://eif-dt.example/oslc/shapes/resources']}


def test_capabilities_live_in_typed_services_only():
    graph = rdf_graph(provider_payload())
    provider = URIRef('https://eif-dt.example/oslc/providers/eif')
    services = list(graph.objects(provider, OSLC.service))
    assert len(services) == 1 and (services[0], RDF.type, OSLC.Service) in graph
    capability = next(graph.objects(services[0], OSLC.queryCapability))
    assert (capability, RDF.type, OSLC.QueryCapability) in graph
    assert list(graph.objects(provider, OSLC.queryCapability)) == []
    assert list(graph.objects(provider, OSLC.resourceShape)) == []
    turtle = graph.serialize(format='turtle')
    assert '@prefix oslc: <http://open-services.net/ns/core#>' in turtle and 'ns1:' not in turtle


def app():
    application = FastAPI()
    from backend.oslc_service.errors import install
    install(application)

    @application.get('/oslc/thing')
    def thing(request: Request):
        # Blank nodes make each serialization differ; the ETag must still be stable.
        return represent({'uri': 'https://eif-dt.example/oslc/thing', 'title': 'Thing',
                          'services': [{'domain': 'http://open-services.net/ns/cm#'}]}, request)

    @application.get('/oslc/missing')
    def missing():
        raise HTTPException(404, 'No such OSLC resource')
    return application


def test_etag_and_conditional_get():
    client = TestClient(app())
    first = client.get('/oslc/thing', headers={'Accept': 'text/turtle'})
    etag = first.headers['etag']
    assert first.status_code == 200 and etag.startswith('"')
    again = client.get('/oslc/thing', headers={'Accept': 'text/turtle', 'If-None-Match': etag})
    assert again.status_code == 304 and again.headers['etag'] == etag and again.content == b''
    other = client.get('/oslc/thing', headers={'Accept': 'application/rdf+xml'})
    assert other.headers['etag'] != etag


def test_errors_are_oslc_error_in_requested_rdf():
    client = TestClient(app())
    response = client.get('/oslc/missing', headers={'Accept': 'text/turtle'})
    assert response.status_code == 404 and response.headers['content-type'].startswith('text/turtle')
    graph = Graph().parse(data=response.text, format='turtle')
    error = next(graph.subjects(RDF.type, OSLC.Error))
    assert str(next(graph.objects(error, OSLC.statusCode))) == '404'
    assert 'No such OSLC resource' in str(next(graph.objects(error, OSLC.message)))
    json_response = client.get('/oslc/missing', headers={'Accept': 'application/json'})
    assert json_response.json()['code'] == 'NOT_FOUND'


def test_malformed_where_is_rejected():
    import pytest
    from backend.Services.oslc_query_service import OSLCQueryService, OSLCQueryValidationError
    with pytest.raises(OSLCQueryValidationError):
        OSLCQueryService._parse_condition('dcterms:title==')
    assert OSLCQueryService._parse_condition('dcterms:title="Bearing"').operator == '='
    assert OSLCQueryService._parse_condition('oslc_cm:relatedChangeRequest=<https://eif-dt.example/cr/1>').operator == '='


def test_canonical_uri_forms_and_legacy_mapping():
    from backend.oslc_service.identity import canonical_path, resource_uri, split_resource_uri
    uri = resource_uri('https://eif-dt.example', {'uri': 'urn:part:1', 'ontology_id': 'v1'}, 'x')
    assert uri == 'https://eif-dt.example/oslc/ontologies/v1/resources/uri%3Aurn%3Apart%3A1'
    assert split_resource_uri(uri) == ('uri:urn:part:1', 'v1')
    legacy = 'https://eif-dt.example/oslc/resources/uri%3Aurn%3Apart%3A1?ontology_id=v1'
    assert split_resource_uri(legacy) == ('uri:urn:part:1', 'v1')
    assert canonical_path('/oslc/resources/uri%3Aurn%3Apart%3A1', 'ontology_id=v1') == '/oslc/ontologies/v1/resources/uri%3Aurn%3Apart%3A1'
    assert canonical_path('/oslc/trs/base', 'offset=5') == '/oslc/trs/base?offset=5'
    assert split_resource_uri('https://eif-dt.example/oslc/trs/base') == (None, None)


def test_reporting_keys_match_across_uri_forms_and_old_feeds_rebuild_once():
    from backend.data_pipeline_service import reporting_store, reporting_trs
    old = 'http://p/oslc/resources/r?ontology_id=v1'
    new = 'http://p/oslc/ontologies/v1/resources/r'
    assert reporting_store.resource_key(old) == reporting_store.resource_key(new)
    assert reporting_trs.begin({}, 'x')['uri_scheme'] == reporting_trs.URI_SCHEME
