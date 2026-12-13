"""Engineering investigations read from the published knowledge graph (the Engineering ODS ontology or any customer
ontology with the same roles). One data set per published ontology; nothing about a product or case is built in.

An ontology is an investigation source when it is published and holds both an ``impacts`` link (change to affected
object) and a ``considersAlternative`` link (investigation to option), under the role names of the active mapping profile.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any

CACHE_SECONDS = 30  # a publication shows up after at most this long; opening one case reads the graph once
_cache: dict[str, Any] = {'at': 0.0, 'roles': None, 'data': []}
_lock = threading.Lock()

SOURCES = '''MATCH (p:OntologyPublication {status: 'published', current: true})
WITH p.ontology_id AS ontology_id, max(toString(p.published_at)) AS published_at
WHERE EXISTS { MATCH (:OntologyResource {ontology_id: ontology_id})-[r]->() WHERE r.predicate ENDS WITH $impacts_slash OR r.predicate ENDS WITH $impacts_hash }
  AND EXISTS { MATCH (:OntologyResource {ontology_id: ontology_id})-[r]->() WHERE r.predicate ENDS WITH $options_slash OR r.predicate ENDS WITH $options_hash }
RETURN ontology_id, published_at ORDER BY published_at DESC, ontology_id'''
NODES = '''MATCH (n:OntologyResource {ontology_id: $id}) WHERE n.kind IN ['individual', 'resource']
RETURN n.iri AS iri, n.label AS label, n.rdf_types AS types, n.rdf_properties AS properties'''
LINKS = '''MATCH (a:OntologyResource {ontology_id: $id})-[r]->(b:OntologyResource {ontology_id: $id})
WHERE r.predicate IS NOT NULL RETURN a.iri AS source, r.predicate AS predicate, b.iri AS target ORDER BY source, predicate, target'''


def _short(uri: str) -> str:
    return uri.rsplit('/', 1)[-1].rsplit('#', 1)[-1]


def _clean(value: Any) -> str:
    return str(value or '').replace('–', '-').replace('—', '-')


def build(nodes: list[dict], links: list[dict], ontology_id: str, published_at: str) -> dict[str, Any]:
    """Graph rows in the shape the investigation engine reads: records by business id, and short-named links."""
    parsed, owners = [], {}
    for node in nodes:
        raw = node.get('properties') or {}
        values = {_short(key): items[0].get('value') for key, items in (json.loads(raw) if isinstance(raw, str) else raw).items() if items}
        external = str(values.pop('externalId', '') or _short(node['iri']))
        values.pop('label', None)
        parsed.append((node, values, external))
        owners.setdefault(external.rsplit(':', 1)[-1], set()).add(external)
    ids, records = {}, {}
    for node, values, external in parsed:
        short = external.rsplit(':', 1)[-1]
        identity = short if len(owners[short]) == 1 and short not in records else external  # a scoped id stays whole when its short form is ambiguous
        types = [t for t in node.get('types') or [] if not t.startswith('http://www.w3.org/')]
        if not types:
            continue
        ids[node['iri']] = identity
        records[identity] = {**values, 'id': identity, 'label': _clean(node.get('label') or identity), 'class': _short(types[0])}
    return {'records': records, 'as_of': (published_at or '')[:10], 'source': ontology_id,
            'links': sorted((ids[row['source']], _short(row['predicate']), ids[row['target']]) for row in links if row['source'] in ids and row['target'] in ids)}


def datasets(roles: dict[str, str]) -> list[dict[str, Any]]:
    """Every published investigation source, latest publication first. Raises when the graph cannot be read."""
    key = (roles['impacts'], roles['considersAlternative'])
    with _lock:
        if _cache['roles'] == key and time.monotonic() - _cache['at'] < CACHE_SECONDS:
            return _cache['data']
        from backend.core.db_config import get_config, get_driver  # noqa: PLC0415
        with get_driver().session(database=get_config().database) as session:
            sources = session.run(SOURCES, impacts_slash=f'/{key[0]}', impacts_hash=f'#{key[0]}', options_slash=f'/{key[1]}', options_hash=f'#{key[1]}').data()
            data = [build(session.run(NODES, id=row['ontology_id']).data(), session.run(LINKS, id=row['ontology_id']).data(), row['ontology_id'], row['published_at'])
                    for row in sources]
        _cache.update(at=time.monotonic(), roles=key, data=data)
        return data
