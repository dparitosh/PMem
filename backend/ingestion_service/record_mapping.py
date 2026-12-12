"""One declarative mapping for JSON and XML business records.

Both formats are read into the same tree, so one mapping yields the same typed
records and the same named links. A mapping can be written by hand or detected
from the file. This module only reads: graph writes stay with the importer.

    {"records": [{"records_path": "cases", "entity": "DecisionCase",
                  "identifier": "id", "properties": {"title": "name"},
                  "links": [{"type": "has_criterion", "path": "criteria.id",
                             "target": "Criterion"}]}]}

``entity_field`` takes the record type from each record instead of ``entity``.
``properties`` is optional; without it every plain value is kept.
``identity_scope: "type"`` allows the same identifier in different types.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from defusedxml import ElementTree as ET

JSON_SUFFIXES = {'.json', '.jsonld', '.json-ld'}
SUPPORTED_SUFFIXES = JSON_SUFFIXES | {'.xml'}
MAX_DEPTH = 64
MAX_RECORD_TYPES = 200
IDENTIFIER_FIELDS = ('id', '@id', 'uid', 'uuid', 'identifier', 'number')
TYPE_FIELDS = ('entity_type', '@type', 'element_type')
NAME_FIELDS = ('name', 'title', 'label')
# Owned by the importer; a source value must never replace them.
RESERVED = frozenset({
    'id', 'import_id', 'import_row_key', 'entity_type', 'element_type', 'source_element_name',
    'source_id', 'uuid', 'iri', 'identity_origin', 'ref_ids', 'ontology_prefix', 'source_ontology', 'source_filename',
})
_IRREGULAR = {'criteria': 'criterion', 'indices': 'index', 'people': 'person', 'analyses': 'analysis'}


def _local(name: Any) -> str:
    return str(name).rsplit('}', 1)[-1]


def _snake(text: Any) -> str:
    text = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', _local(text))
    return re.sub(r'[^A-Za-z0-9]+', '_', text).strip('_').lower()


def _pascal(text: Any) -> str:
    name = ''.join(part[:1].upper() + part[1:] for part in re.split(r'[^A-Za-z0-9]+', _local(text)) if part)
    return name if name[:1].isalpha() else 'Record' + name


def _singular(text: str) -> str:
    low = text.lower()
    if low in _IRREGULAR:
        return _IRREGULAR[low]
    if low.endswith('ies') and len(low) > 4:
        return text[:-3] + 'y'
    if low.endswith('s') and not low.endswith(('ss', 'us', 'is')):
        return text[:-1]
    return text


def _xml_tree(element: Any, depth: int = 0) -> Any:
    if depth > MAX_DEPTH:
        raise ValueError(f'The file is nested more than {MAX_DEPTH} levels deep')
    text = (element.text or '').strip()
    if not len(element) and not element.attrib:
        return text
    names: dict[str, str] = {}
    out: dict[str, Any] = {}

    def add(qualified: str, value: Any, repeat: bool) -> None:
        key = _local(qualified)
        if names.setdefault(key, qualified) != qualified or (key in out and not repeat):
            raise ValueError(f'"{key}" is used for two different things in <{_local(element.tag)}>')
        if key in out:
            out[key] = [*out[key], value] if isinstance(out[key], list) else [out[key], value]
        else:
            out[key] = value

    for key, value in element.attrib.items():
        add(key, value, False)
    attributes = set(out)
    for child in element:
        if not isinstance(child.tag, str):
            continue
        if _local(child.tag) in attributes:
            raise ValueError(f'"{_local(child.tag)}" is both an attribute and an element in <{_local(element.tag)}>')
        add(child.tag, _xml_tree(child, depth + 1), True)
    if text:
        out['text' if 'text' not in out else '_text'] = text
    return out


def read_tree(filename: str, content: bytes) -> Any:
    suffix = Path(filename).suffix.lower()
    if suffix in JSON_SUFFIXES:
        try:
            tree = json.loads(content.decode('utf-8-sig'))
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
            raise ValueError(f'The JSON file cannot be read: {exc}') from exc
    elif suffix == '.xml':
        try:
            root = ET.fromstring(content, forbid_dtd=True)
        except ET.ParseError as exc:
            raise ValueError(f'The XML file cannot be read: {exc}') from exc
        tree = _xml_tree(root)
    else:
        raise ValueError('Record mapping supports .json, .jsonld and .xml files')
    if not isinstance(tree, (dict, list)):
        raise ValueError('The file contains no records')
    return tree


def values_at(value: Any, path: str) -> list[Any]:
    """Every value at a dotted path. Lists are walked; no expressions."""
    if isinstance(value, list):
        return [found for item in value for found in values_at(item, path)]
    if not path:
        return [value]
    if not isinstance(value, dict):
        return []
    if path in value:
        found = value[path]
        return list(found) if isinstance(found, list) else [found]
    head, _, rest = path.partition('.')
    return values_at(value[head], rest) if rest and head in value else []


def _scalar(value: Any) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))


def _plain(record: dict, skip: set[str], prefix: str = '') -> dict[str, Any]:
    """Plain values of one record; nested records are handled by their own type."""
    out: dict[str, Any] = {}
    for key, value in record.items():
        full = f'{prefix}.{key}' if prefix else str(key)
        if full in skip or value is None or value == '':
            continue
        if isinstance(value, dict):
            out.update(_plain(value, skip, full))
        elif isinstance(value, list) and not all(_scalar(item) for item in value):
            if not any(item.startswith(full + '.') for item in skip):
                out[full] = json.dumps(value, sort_keys=True, ensure_ascii=False)
        else:
            out[full] = value
    return out


def _records_of(mapping: dict) -> list[dict]:
    return mapping['records'] if isinstance(mapping.get('records'), list) else [mapping]


def validate_mapping(mapping: Any) -> dict:
    if not isinstance(mapping, dict):
        raise ValueError('A source mapping must be an object')
    records = _records_of(mapping)
    if not records or len(records) > MAX_RECORD_TYPES:
        raise ValueError(f'A source mapping needs 1 to {MAX_RECORD_TYPES} record types')
    if mapping.get('identity_scope', 'file') not in {'file', 'type'}:
        raise ValueError('identity_scope must be "file" or "type"')
    for spec in records:
        if not isinstance(spec, dict) or not (spec.get('entity') or spec.get('entity_field')):
            raise ValueError('Each record type needs an entity name or an entity_field')
        if spec.get('entity') and not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}', str(spec['entity'])):
            raise ValueError(f'"{spec["entity"]}" is not a valid record type name')
        properties = spec.get('properties')
        if properties is not None and (not isinstance(properties, dict)
                                       or any(not isinstance(name, str) or not name for name in properties.values())):
            raise ValueError('Record properties must map source fields to property names')
        taken = RESERVED.intersection((properties or {}).values())
        if taken:
            raise ValueError('These property names are reserved: ' + ', '.join(sorted(taken)))
        if len(set((properties or {}).values())) != len(properties or {}):
            raise ValueError('Two source fields cannot map to the same property')
        for link in spec.get('links') or []:
            if not isinstance(link, dict) or not link.get('path') or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}', str(link.get('type') or '')):
                raise ValueError('Each link needs a type and a path')
    return mapping


def map_tree(tree: Any, mapping: dict) -> dict[str, Any]:
    """Typed rows and named links. Bad identities stop the import; unresolved links are reported."""
    validate_mapping(mapping)
    scoped = mapping.get('identity_scope') == 'type'
    rows: dict[str, dict] = {}
    by_source: dict[str, list[str]] = {}
    pending: list[tuple[str, dict, str]] = []
    for spec in _records_of(mapping):
        path = str(spec.get('records_path') or '')
        found = values_at(tree, path)
        identifier = str(spec.get('identifier') or 'id')
        links = spec.get('links') or []
        skip = set(spec.get('skip') or [])
        for index, record in enumerate(found, 1):
            where = f'{path or "file"} record {index}'
            if not isinstance(record, dict):
                raise ValueError(f'{where} is not a record')
            ids = [item for item in values_at(record, identifier) if _scalar(item) and item not in (None, '')]
            if len(ids) != 1:
                raise ValueError(f'{where} needs exactly one value in "{identifier}"')
            source_id = str(ids[0])
            entity = spec.get('entity')
            if spec.get('entity_field'):
                kinds = values_at(record, spec['entity_field'])
                if len(kinds) != 1 or not str(kinds[0] or '').strip():
                    raise ValueError(f'{where} needs exactly one value in "{spec["entity_field"]}"')
                entity = _pascal(str(kinds[0]).split(':')[-1].split('#')[-1])
            row_id = f'{entity}:{source_id}' if scoped else source_id
            row: dict[str, Any] = {'id': row_id, 'import_row_key': row_id, 'entity_type': entity,
                                   'source_element_name': entity}
            if scoped:
                row['source_id'] = source_id
            if spec.get('properties') is None:
                consumed = skip | {identifier, str(spec.get('entity_field') or '')}
                for key, value in _plain(record, consumed).items():
                    row['source.' + key if key in RESERVED else key] = value
            else:
                for source, target in spec['properties'].items():
                    values = [item for item in values_at(record, source) if item not in (None, '')]
                    if values:
                        plain = all(_scalar(item) for item in values)
                        value = values[0] if len(values) == 1 else values
                        row[target] = value if plain else json.dumps(value, sort_keys=True, ensure_ascii=False)
            if not row.get('name'):
                names = [row[field] for field in NAME_FIELDS if _scalar(row.get(field)) and row.get(field)]
                row['name'] = str(names[0]) if names else source_id
            if row_id in rows:
                if rows[row_id] != row:
                    raise ValueError(f'Identifier "{source_id}" is used by two different records')
            else:
                rows[row_id] = row
                by_source.setdefault(source_id, []).append(row_id)
            for link in links:
                for target in values_at(record, link['path']):
                    if _scalar(target) and target not in (None, ''):
                        pending.append((row_id, link, str(target)))
    if not rows:
        raise ValueError('The source mapping found no records in this file')
    edges: dict[tuple[str, str, str], dict] = {}
    unresolved: list[dict] = []
    for source, link, target in pending:
        matches = [key for key in by_source.get(target, [])
                   if not link.get('target') or rows[key]['entity_type'] == link['target']]
        if len(matches) != 1:
            unresolved.append({'from': source, 'type': link['type'], 'to': target,
                               'reason': 'not found' if not matches else 'matches more than one record'})
            continue
        kind = _snake(link['type'])
        edges.setdefault((source, kind, matches[0]), {
            'from_props': {'id': source}, 'to_props': {'id': matches[0]}, 'type': kind, 'properties': {}})
    return {'rows': list(rows.values()), 'relationships': list(edges.values()), 'unresolved': unresolved}


def _key(record: dict, wanted: tuple[str, ...]) -> str | None:
    lowered = {str(key).lower(): key for key in record}
    for name in wanted:
        key = lowered.get(name)
        if key is not None and _scalar(record[key]) and str(record[key] if record[key] is not None else '').strip():
            return key
    return None


def detect_mapping(tree: Any) -> dict:
    """Propose a mapping: identified objects are records; nesting and resolvable references are links."""
    specs: list[dict] = []

    def is_records(value: Any) -> bool:
        items = value if isinstance(value, list) else [value]
        if not items or not all(isinstance(item, dict) for item in items):
            return False
        keys = {_key(item, IDENTIFIER_FIELDS) for item in items}
        return len(keys) == 1 and None not in keys

    def visit(items: list[dict], path: str, key: str, parent: dict | None, local: str, depth: int) -> None:
        if depth > MAX_DEPTH:
            raise ValueError(f'The file is nested more than {MAX_DEPTH} levels deep')
        current, base = parent, local
        if is_records(items):
            identifier = _key(items[0], IDENTIFIER_FIELDS)
            kinds = {_key(item, TYPE_FIELDS) for item in items}
            kind = next(iter(kinds)) if len(kinds) == 1 else None
            current = {'records_path': path, 'identifier': identifier, 'links': [], 'skip': []}
            if kind:
                current['entity_field'] = kind
            else:
                current['entity'] = _pascal(_singular(_local(key))) if key else 'Record'
            specs.append(current)
            if len(specs) > MAX_RECORD_TYPES:
                raise ValueError(f'More than {MAX_RECORD_TYPES} record types were found; write a mapping instead')
            if parent is not None:
                link = {'type': 'has_' + _snake(_singular(_local(key))), 'path': f'{local}.{identifier}'}
                if current.get('entity'):
                    link['target'] = current['entity']
                parent['links'].append(link)
                parent['skip'].append(local)
            base = ''
        children: dict[str, list[dict]] = {}
        for item in items:
            for name, value in item.items():
                for child in value if isinstance(value, list) else [value]:
                    if isinstance(child, dict):
                        children.setdefault(str(name), []).append(child)
        for name, nested in children.items():
            if '.' in name:
                continue
            visit(nested, f'{path}.{name}' if path else name, name, current,
                  f'{base}.{name}' if base else name, depth + 1)

    roots = [item for item in tree if isinstance(item, dict)] if isinstance(tree, list) else [tree]
    if isinstance(tree, list) and len(roots) != len(tree):
        raise ValueError('Every item in the JSON list must be an object')
    visit(roots, '', '', None, '', 0)
    if not specs:
        raise ValueError('No records with an identifier (' + ', '.join(IDENTIFIER_FIELDS) + ') were found in this file')
    # The same name at two places means one business type only if nothing conflicts.
    mapping: dict[str, Any] = {'records': specs}
    seen: dict[str, set[str]] = {}
    owners: dict[str, set[str]] = {}
    for spec in specs:
        for record in values_at(tree, spec['records_path']):
            source_id = str(record[spec['identifier']])
            kind = spec.get('entity') or _pascal(str(record[spec['entity_field']]).split(':')[-1].split('#')[-1])
            owners.setdefault(source_id, set()).add(kind)
            for field, value in record.items():
                items = value if isinstance(value, list) else [value]
                if field != spec['identifier'] and items and all(_scalar(item) for item in items):
                    seen.setdefault(f'{id(spec)}|{field}', set()).update(str(item) for item in items if item not in (None, ''))
    if any(len(kinds) > 1 for kinds in owners.values()):
        mapping['identity_scope'] = 'type'
    for spec in specs:
        for marker, values in seen.items():
            owner, field = marker.split('|', 1)
            stem = re.fullmatch(r'(.+?)_(?:ids?|refs?)', _snake(field))
            if owner != str(id(spec)) or not stem or not values or not all(len(owners.get(item, ())) == 1 for item in values):
                continue
            name = 'references' if stem.group(1) == 'ref' else _singular(stem.group(1))
            if re.fullmatch(r'[a-z][a-z0-9_]{0,63}', name):
                spec['links'].append({'type': name, 'path': field})
                spec['skip'].append(field)
    return mapping


def map_file(filename: str, content: bytes, mapping: dict | None = None) -> dict[str, Any]:
    tree = read_tree(filename, content)
    selected = mapping or detect_mapping(tree)
    return {**map_tree(tree, selected), 'mapping': selected}
