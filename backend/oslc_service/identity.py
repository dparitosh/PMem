"""Prefer retained RDF identities while accepting legacy graph element IDs.

Canonical OSLC resource URIs carry the ontology in the path:
    {base}/oslc/ontologies/{ontology_id}/resources/{reference}
The earlier form {base}/oslc/resources/{reference}?ontology_id=... still
resolves, and stored TRS events in that form are emitted canonically.
"""
from urllib.parse import parse_qs, urlsplit, quote


def resource_reference(properties, element_id):
    for key in ('uri', 'rdf_uri', 'iri'):
        value = str(properties.get(key) or '')
        if urlsplit(value).scheme in {'http', 'https', 'urn'} and not any(c.isspace() for c in value):
            return 'uri:' + value
    return str(element_id)


def resource_uri(base, properties, element_id):
    reference = quote(resource_reference(properties, element_id), safe='')
    version = properties.get('ontology_id')
    if version:
        return base.rstrip('/') + '/oslc/ontologies/' + quote(str(version), safe='') + '/resources/' + reference
    return base.rstrip('/') + '/oslc/resources/' + reference


def canonical_path(path, query=''):
    """Rewrite /oslc/resources/{ref}?ontology_id=X to the canonical path; other paths are unchanged."""
    ontology = (parse_qs(query.lstrip('?')).get('ontology_id') or [''])[0]
    if path.startswith('/oslc/resources/') and ontology:
        reference = path[len('/oslc/resources/'):]
        rest = '&'.join(part for part in query.lstrip('?').split('&') if part and not part.startswith('ontology_id='))
        return '/oslc/ontologies/' + quote(ontology, safe='') + '/resources/' + reference + ('?' + rest if rest else '')
    return path + (('?' + query.lstrip('?')) if query.lstrip('?') else '')


def split_resource_uri(uri):
    """(reference, ontology_id) for either URI form; (None, None) for non-resource URIs."""
    from urllib.parse import unquote
    parts = urlsplit(uri)
    path = parts.path
    if path.startswith('/oslc/ontologies/') and '/resources/' in path:
        ontology, _, reference = path[len('/oslc/ontologies/'):].partition('/resources/')
        return (unquote(reference), unquote(ontology)) if ontology and reference else (None, None)
    if path.startswith('/oslc/resources/'):
        ids = parse_qs(parts.query).get('ontology_id', [])
        return unquote(path[len('/oslc/resources/'):]), (ids[0] if len(ids) == 1 else None)
    return None, None
