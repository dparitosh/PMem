"""The EIF ontology stack: every ontology placed in one of four layers, with one current version per family.

Layers 1-2 are the embedded foundation (foundation.py). Layers 3-4 are registered ontologies, placed by the prefix
rules in resources/ontology-stack.json (first match wins). Read only."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

CONFIG = Path(__file__).with_name('resources') / 'ontology-stack.json'
RANK = {'approved': 0, 'in_review': 1, 'draft': 2}


def load_config(path: Path = CONFIG) -> dict[str, Any]:
    config = json.loads(path.read_text(encoding='utf-8'))
    layers = {layer['id'] for layer in config['layers']}
    for rule in config['rules']:
        if rule['layer'] not in layers:
            raise ValueError(f"Ontology stack rule names an unknown layer: {rule['layer']}")
        re.compile(rule['match'])
    return config


def _entry(o: dict) -> dict[str, Any]:
    stats = o.get('statistics') or {}
    return {'ontology_id': o.get('ontology_id'), 'prefix': o.get('prefix'), 'name': o.get('ontology_name') or o.get('prefix'),
            'status': o.get('lifecycle_status') or o.get('status'), 'created_at': o.get('created_at'),
            'classes': stats.get('classes') or stats.get('class_count'), 'properties': stats.get('properties') or stats.get('property_count')}


def _current(members: list[dict]) -> tuple[dict, list[dict]]:
    """The approved, newest version is current; the others are its history (newest first)."""
    ordered = sorted(members, key=lambda e: e.get('created_at') or '', reverse=True)
    current = min(ordered, key=lambda e: RANK.get(e.get('status') or '', 3))
    return current, [e for e in ordered if e is not current]


def build(ontologies: list[dict], foundation_meta: dict | None, config: dict | None = None) -> dict[str, Any]:
    config = config or load_config()
    families: dict[tuple[str, str], dict] = {}
    unplaced = []
    for o in ontologies:
        prefix = str(o.get('prefix') or '')
        rule = next((r for r in config['rules'] if re.search(r['match'], prefix)), None)
        if not rule:
            unplaced.append(_entry(o))
            continue
        key = (rule['layer'], rule['family'])
        families.setdefault(key, {'family': rule['family'], 'standard': rule.get('standard') or None, 'members': []})['members'].append(_entry(o))
    layers = []
    for layer in config['layers']:
        out = {k: layer[k] for k in ('id', 'number', 'title', 'purpose', 'source')}
        if layer['id'] == 'foundation':
            meta = foundation_meta or {}
            out['ontologies'] = [{'name': 'PCA IDO (ISO 23726-1 context)', 'version': meta.get('version'), 'status': 'embedded', 'source': meta.get('source')},
                                 *({'name': m.get('name'), 'version': m.get('version'), 'status': 'embedded', 'source': m.get('source')} for m in meta.get('modules') or [])]
        elif layer['id'] == 'application':
            out['ontologies'] = [{'name': 'EIF business core', 'version': (foundation_meta or {}).get('depo_module_version'), 'status': 'embedded',
                                  'builds_on': 'Industry foundation'}]
        else:
            out['ontologies'] = []
            for (layer_id, _), fam in sorted(families.items(), key=lambda item: item[0][1]):
                if layer_id != layer['id']:
                    continue
                current, history = _current(fam['members'])
                out['ontologies'].append({**current, 'family': fam['family'], 'standard': fam['standard'], 'history': history})
            if layer['id'] == 'standards':
                registered = {fam['family'] for (layer_id, _), fam in families.items() if layer_id == 'standards'}
                out['not_registered'] = [s for s in config.get('standards_not_registered') or [] if s.get('name') not in registered]
        layers.append(out)
    return {'layers': layers, 'not_placed': unplaced, 'registered_total': len(ontologies),
            'families': len(families)}
