"""Keep the Windchill ontology in step with the Windchill data EIF has ingested.

The Windchill types, attributes and links are the ones the poller itself sent to EIF (kept in its state, with a one-time
read-only backfill for changes sent before this step existed); the data pipeline's own storage is not read. How each
concept is named, which domain it belongs to and what it matches come from config/windchill-ontology.json. When the
resulting ontology differs from the last one registered, the same policy and quality checks as an engineering import run,
and a new draft is registered with the ontology service. Approval stays with a person.
"""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

import httpx

log = logging.getLogger('eif.windchill_ontology')
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = ROOT / 'config' / 'windchill-ontology.json'
MATCHES = ('exactMatch', 'closeMatch')


def load_config(path: str | Path | None = None) -> dict:
    config = json.loads(Path(path or DEFAULT_CONFIG).read_text(encoding='utf-8'))
    domains = set(config.get('domains') or {})
    for kind in ('types', 'relationships'):
        for key, entry in (config.get(kind) or {}).items():
            if entry.get('domain') not in domains:
                raise ValueError(f'{kind} {key}: domain must be one of {sorted(domains)}')
    for key in ('iri', 'name', 'prefix', 'label'):
        if not (config.get('ontology') or {}).get(key):
            raise ValueError(f'ontology.{key} is required')
    return config


def remember(state: dict, results) -> None:
    """Add the types, attributes and links of the changes just sent (or mapped) to what the poller has seen."""
    seen = state.setdefault('windchill_concepts', {'types': {}, 'links': []})
    for result in results:
        found = getattr(result, 'concepts', None)
        if not found:
            continue
        for kind, attributes in found.get('types', {}).items():
            seen['types'][kind] = sorted(set(seen['types'].get(kind, [])) | set(attributes))
        seen['links'] = sorted(set(seen['links']) | set(found.get('links', [])))


def _local(name: str) -> str:
    return ''.join(c if c.isalnum() or c == '_' else '_' for c in name).strip('_') or 'Unnamed'


def _lit(text: str) -> str:
    return '"' + str(text).replace('\\', '\\\\').replace('"', '\\"').replace('\n', ' ') + '"@en'


def build_turtle(config: dict, seen: dict) -> tuple[str, list[str]]:
    """The Windchill ontology for what was seen, and the names that have no domain yet."""
    ns = dict(config['namespaces'])
    head = [f'@prefix {p}: <{iri}> .' for p, iri in sorted(ns.items())]
    head += ['@prefix dc: <http://purl.org/dc/elements/1.1/> .', '@prefix owl: <http://www.w3.org/2002/07/owl#> .',
             '@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .', '@prefix skos: <http://www.w3.org/2004/02/skos/core#> .', '']
    o = config['ontology']
    body = [f'<{o["iri"]}> a owl:Ontology ;\n    rdfs:label {_lit(o["label"])} ;\n    rdfs:comment {_lit(o.get("comment", ""))} .', '']
    unassigned, types = [], config.get('types') or {}
    names = sorted(set(seen['types']) | {k for k, v in types.items() if v.get('always')})
    for kind in names:
        entry = types.get(kind) or {'class': f'wc:{_local(kind)}', 'label': f'Windchill {kind}', 'domain': 'unassigned'}
        if kind not in types:
            unassigned.append(kind)
        lines = [f'{entry["class"]} a owl:Class', f'rdfs:label {_lit(entry.get("label", kind))}', 'dc:source "Windchill"',
                 f'dc:subject {_lit(config["domains"][entry["domain"]])}']
        if entry.get('comment'):
            lines.append(f'rdfs:comment {_lit(entry["comment"])}')
        for match in MATCHES:
            if entry.get(match):
                lines.append(f'skos:{match} {entry[match]}')
        if entry.get('exactMatch'):
            lines.append(f'owl:equivalentClass {entry["exactMatch"]}')
        body += [' ;\n    '.join(lines) + ' .', '']
        for attribute in seen['types'].get(kind, []):
            prop = f'wc:{_local(kind)}_{_local(attribute)}'
            lines = [f'{prop} a owl:DatatypeProperty', f'rdfs:label {_lit(attribute.replace("_", " "))}', f'rdfs:domain {entry["class"]}']
            target = (config.get('attributes') or {}).get(attribute)
            if target:
                lines.append(f'skos:closeMatch {target}')
            else:
                unassigned.append(f'{kind}.{attribute}')
            body += [' ;\n    '.join(lines) + ' .', '']
    links = config.get('relationships') or {}
    for kind in sorted(set(seen['links']) | {k for k, v in links.items() if v.get('always')}):
        entry = links.get(kind) or {'property': f'wc:{_local(kind)}', 'label': kind, 'domain': 'unassigned'}
        if kind not in links:
            unassigned.append(kind)
        lines = [f'{entry["property"]} a owl:ObjectProperty', f'rdfs:label {_lit(entry.get("label", kind))}',
                 f'dc:subject {_lit(config["domains"][entry["domain"]])}']
        if entry.get('comment'):
            lines.append(f'rdfs:comment {_lit(entry["comment"])}')
        for side, axis in (('from', 'rdfs:domain'), ('to', 'rdfs:range')):
            if entry.get(side) and entry[side] in types:
                lines.append(f'{axis} {types[entry[side]]["class"]}')
        for match in MATCHES:
            if entry.get(match):
                lines.append(f'skos:{match} {entry[match]}')
        body += [' ;\n    '.join(lines) + ' .', '']
    for prop in ('dc:source', 'dc:subject', 'skos:closeMatch', 'skos:exactMatch'):
        body.append(f'{prop} a owl:AnnotationProperty .')
    return '\n'.join(head + body) + '\n', unassigned


def _entities(turtle: str) -> list[dict[str, str]]:
    from backend.ingestion_service.engineering_workflow import EngineeringWorkflow
    return EngineeringWorkflow._governance_entities(turtle)


async def checks(http: httpx.AsyncClient, base: str, token: str, turtle: str) -> dict:
    """The policy evaluation and quality gate an engineering import runs before registering an ontology."""
    from backend.eif_platform.decision_policy import decision
    data = turtle.encode('utf-8')
    headers = {'Authorization': f'Bearer {token}'}
    policy = await http.post(f'{base}/api/v1/ontologies/policies/evaluate', headers=headers, json={
        'decision': decision(operation='ontology_import', decision_maker='windchill-orchestration',
                             artifact_sha256=hashlib.sha256(data).hexdigest(), source_sha256=hashlib.sha256(data).hexdigest(),
                             reasoning='Windchill ontology built from ingested Windchill data; lifecycle approval remains required.'),
        'exception_policy_ids': []})
    policy.raise_for_status()
    quality = await http.post(f'{base}/api/v1/ontologies/quality-gate', headers=headers, json={
        'entities': _entities(turtle), 'deduplicate': True, 'deduplication_mode': 'resource_identity'})
    quality.raise_for_status()
    return {'policy': policy.json(), 'quality': quality.json()}


async def refresh(settings, state: dict, mcp_headers: dict | None = None, *, map_changes=None,
                  transport: httpx.AsyncBaseTransport | None = None) -> str:
    if 'windchill_concepts' not in state:
        numbers = sorted(state.get('changes') or {})
        if numbers and map_changes is not None:
            remember(state, await map_changes(numbers, mcp_headers))
        state.setdefault('windchill_concepts', {'types': {}, 'links': []})
    seen = state['windchill_concepts']
    if not seen['types'] and not seen['links']:
        return 'no Windchill data yet'
    config = load_config(settings.ontology_config)
    turtle, unassigned = build_turtle(config, seen)
    digest = hashlib.sha256(turtle.encode('utf-8')).hexdigest()
    done = state.get('windchill_ontology') or {}
    if digest == done.get('digest'):
        return 'up to date'
    if unassigned:
        log.warning('Windchill data without a domain in %s: %s', settings.ontology_config or DEFAULT_CONFIG, ', '.join(unassigned))
    o, base = config['ontology'], settings.ontology_base.rstrip('/')
    async with httpx.AsyncClient(timeout=120, transport=transport) as http:
        gate = await checks(http, base, settings.ontology_token, turtle)
        reply = await http.post(f'{base}/api/v1/ontologies/register',
                                headers={'Authorization': f'Bearer {settings.ontology_token}'},
                                data={'ontology_name': o['name'], 'prefix': o['prefix'], 'source': 'windchill-orchestration:' + digest,
                                      'description': 'Built from the Windchill data EIF ingested; each concept carries its domain.',
                                      'extra_metadata': json.dumps({'unassigned': unassigned, 'policy': gate['policy'],
                                                                    'quality': gate['quality']})},
                                files={'artifact': ('windchill_ap242_product_alignment.ttl', turtle.encode('utf-8'), 'text/turtle')})
        reply.raise_for_status()
        draft = reply.json()
    state['windchill_ontology'] = {'digest': digest, 'ontology_id': draft.get('ontology_id'), 'unassigned': unassigned,
                                   'at': draft.get('created_at')}
    return f"new draft {draft.get('ontology_id')}" + (f"; no domain yet: {', '.join(unassigned)}" if unassigned else '')
