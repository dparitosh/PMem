"""The OSLC client works with standard providers that answer only in RDF."""
import httpx
import pytest

BASE = 'https://plm.eif-dt.example/oslc'
CATALOG = f'''<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns:oslc="http://open-services.net/ns/core#">
  <oslc:ServiceProviderCatalog rdf:about="{BASE}/catalog">
    <oslc:serviceProvider rdf:resource="{BASE}/providers/plm"/>
  </oslc:ServiceProviderCatalog>
</rdf:RDF>'''.encode()
PROVIDER = f'''<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns:oslc="http://open-services.net/ns/core#"
         xmlns:dcterms="http://purl.org/dc/terms/">
  <oslc:ServiceProvider rdf:about="{BASE}/providers/plm">
    <oslc:service><oslc:Service>
      <oslc:domain rdf:resource="http://open-services.net/ns/cm#"/>
      <oslc:queryCapability><oslc:QueryCapability>
        <dcterms:title>Change requests</dcterms:title>
        <oslc:queryBase rdf:resource="{BASE}/query/changes"/>
        <oslc:resourceType rdf:resource="http://open-services.net/ns/cm#ChangeRequest"/>
      </oslc:QueryCapability></oslc:queryCapability>
    </oslc:Service></oslc:service>
  </oslc:ServiceProvider>
</rdf:RDF>'''.encode()
PAGE = f'''@prefix oslc: <http://open-services.net/ns/core#> .
@prefix oslc_cm: <http://open-services.net/ns/cm#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix dcterms: <http://purl.org/dc/terms/> .
<{BASE}/query/changes> rdfs:member <{BASE}/cr/ECR-1>, <{BASE}/cr/ECR-2> .
<{BASE}/cr/ECR-1> a oslc_cm:ChangeRequest ; dcterms:identifier "ECR-1" ; dcterms:title "Bearing seat" .
<{BASE}/cr/ECR-2> a oslc_cm:ChangeRequest ; dcterms:identifier "ECR-2" ; dcterms:title "Clearance class" .
<{BASE}/query/changes?page=1> a oslc:ResponseInfo ; oslc:totalCount 3 ;
    oslc:nextPage <{BASE}/query/changes?page=2> .
'''.encode()


@pytest.fixture
def remote(monkeypatch):
    monkeypatch.setenv('OSLC_REMOTE_ENABLED', 'true')
    monkeypatch.setenv('OSLC_REMOTE_BASE_URL', BASE)
    monkeypatch.setenv('OSLC_REMOTE_CATALOG_PATH', 'catalog')
    seen = []
    routes = {f'{BASE}/catalog': (CATALOG, 'application/rdf+xml'),
              f'{BASE}/providers/plm': (PROVIDER, 'application/rdf+xml'),
              f'{BASE}/query/changes': (PAGE, 'text/turtle')}

    def fake_peer(method, endpoint, *, params=None, headers=None, budget=None, response_limit=None, **kw):
        seen.append(headers.get('Accept'))
        body, ctype = routes[endpoint]
        return httpx.Response(200, content=body, headers={'content-type': ctype},
                              request=httpx.Request(method, endpoint, params=params))
    import backend.eif_platform.peer_http as peer_http
    monkeypatch.setattr(peer_http, 'peer_response', fake_peer)
    from backend.oslc_service.client import OSLCClient
    return OSLCClient(), seen


def test_discovers_typed_service_capability_and_parses_rdf_query(remote):
    client, seen = remote
    page = client.query('change-requests', {'oslc.pageSize': '2'})
    assert [m['dcterms:identifier'] for m in sorted(page['members'], key=lambda m: m['uri'])] == ['ECR-1', 'ECR-2']
    assert page['oslc:totalCount'] == 3 and page['oslc:nextPage'].endswith('page=2')
    assert all(accept.startswith('application/rdf+xml') for accept in seen)


def test_rdf_conversion_rejects_unknown_media():
    from backend.oslc_service.rdf_payload import to_payload
    with pytest.raises(ValueError, match='Unsupported OSLC representation'):
        to_payload(b'<html/>', 'text/html', BASE)
