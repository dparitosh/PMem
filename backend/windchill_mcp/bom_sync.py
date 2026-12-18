"""Windchill parts and BOM links as CEIM source records, for the graph.

For each part a change affects, the whole structure is read: the parts it uses (down) and the parts that use it (up,
where used), to the top and bottom, with no level or view settings. Only the revision the walk reached is followed:
the affected revision, then the revision each link names (Windchill returns every revision's latest iteration). Down is one GetPartStructure call per affected
part (wc_invoke_action, all levels, read only); when that call fails or the part has no OID, down is read level by
level like up. Up is read one level at a time in batches (BATCH parts per wc_query on ProdMgmt/Parts, GET only). Each
part stays in the view of its own version, e.g. "B.2 (Design)". The records go into the change's PLM event, so
they reach the graph through the same governed path as the change: validation, approval in Change Control, then
publication. Nothing is written to Windchill.

Records (mapping pack data/ceim/mapping-packs/windchill.json):
- Part        source_id = number:revision (SHAFT-1500:B)   name, part_number, revision (B.2 (Design)), state, view
- Document    source_id = Windchill number   name, revision (affected documents such as operations)

Identifiers are Windchill's own numbers with the revision (SHAFT-1500:B; documents keep the number, OP-020), so each
revision is its own node and a change points to the revision it affects. Views of one revision share the node; the
first view read (the affected part's own) is kept and recorded in `view`.
- Revision    newer revision DERIVED_FROM the one before it, for the revisions of each affected part (one view)
- PartUse     parent part HAS_PART child part, one per Windchill usage link, with quantity and line_number when the
              usage link gives them (read down; a where-used link has none)
- AffectedObject  change IMPACTS part or document
"""
from __future__ import annotations

import logging

import re
from collections import deque
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from . import contract

# Calls one MCP tool and returns its rows.
RowReader = Callable[[str, dict], Awaitable[list[dict[str, Any]]]]

log = logging.getLogger(__name__)


VIEW_IN_VERSION = re.compile(r'\(([^()]+)\)\s*$')


BATCH = 25            # parts per Windchill query
MAX_PARTS = 10000     # safety stop for a runaway or cyclic structure; marked as truncated
DEFAULT_VIEW = 'Design'  # only when a part's version names no view


@dataclass(frozen=True)
class BomLimits:
    batch: int = BATCH
    max_parts: int = MAX_PARTS


def _text(row: dict, key: str, size: int = 256) -> str:
    value = row.get(key)
    if isinstance(value, dict):
        value = value.get('Value') or value.get('Display')
    return str(value).strip()[:size] if value not in (None, '') else ''


def _view(row: dict, default: str) -> str:
    view = _text(row, 'View', 40)
    if not view:
        match = VIEW_IN_VERSION.search(_text(row, 'Version'))
        view = match.group(1).strip() if match else ''
    return view if contract.VIEW.match(view or '') else default


REVISION = re.compile(r'^\s*([A-Za-z0-9]+)')


def revision_of(version: str) -> str:
    """The revision of a Windchill version: "B" for "B.2 (Design)". Iterations (.2) and the view are not part of it."""
    match = REVISION.match(str(version or ''))
    return match.group(1) if match else ''


def part_id(number: str, version: str = '') -> str:
    """One graph node per part revision: "SHAFT-1500:B". The iteration and view are attributes (revision, view);
    a part read without a version keeps its number alone."""
    revision = revision_of(version)
    return f'{number}:{revision}' if revision else number


def _revision_order(revision: str) -> tuple:
    """Windchill revision order: A < B < ... < Z < AA; numeric revisions by value."""
    return (0, int(revision), '') if revision.isdigit() else (1, len(revision), revision)


def _part_record(row: dict, view: str) -> dict:
    number = _text(row, 'Number', 64)
    return {'source_type': 'Part', 'source_id': part_id(number, _text(row, 'Version', 64)),
            'attributes': {'name': _text(row, 'Name', 512), 'part_number': number, 'revision': _text(row, 'Version', 64),
                           'state': _text(row, 'State', 64), 'view': view}}


def _is_part(row: dict) -> bool:
    return _text(row, 'ObjectType') == 'Part' or ':wt.part.WTPart:' in _text(row, 'ID')


def _is_document(row: dict) -> bool:
    return _text(row, 'ObjectType') == 'Document' or ':wt.doc.WTDocument:' in _text(row, 'ID')


def _linked(row: dict, direction: str, view: str) -> list[tuple[str, dict, dict | None]]:
    """(link key, other part) pairs. Down: Windchill usage links, each naming the child part. Up: the parent parts
    themselves, kept only in the same view (a part is used in each view's structure separately)."""
    pairs = []
    if direction == 'down':
        for link in row.get('Uses') or []:
            child = link.get('Uses') if isinstance(link, dict) else None
            if isinstance(child, dict) and contract.NUMBER.match(_text(child, 'Number', 64)):
                pairs.append((f"usage:{_text(link, 'ID', 200)}", child, link))
    else:
        for parent in row.get('UsedBy') or []:
            if isinstance(parent, dict) and contract.NUMBER.match(_text(parent, 'Number', 64)) and _view(parent, view) == view:
                pairs.append((f"usedby:{_text(parent, 'ID', 200)}", parent, None))
    return pairs


def _usage_attributes(usage: dict | None) -> dict:
    """Quantity and line number of one Windchill usage link (WTPartUsageLink), when Windchill gives them."""
    if not isinstance(usage, dict):
        return {}
    attributes = {}
    quantity = usage.get('Quantity')
    if isinstance(quantity, dict):
        quantity = quantity.get('Value')
    if isinstance(quantity, (int, float)) and not isinstance(quantity, bool):
        attributes['quantity'] = float(quantity)
    line = usage.get('LineNumber')
    if isinstance(line, dict):
        line = line.get('Value')
    if isinstance(line, (int, float)) and not isinstance(line, bool):
        attributes['line_number'] = int(line)
    return attributes


def _same_revision(rows: list[dict], direction: str, view: str, wanted: dict) -> list[dict]:
    """Windchill returns the latest iteration of every revision of a number. Keep only the revision the walk reached
    (the affected revision, or the revision a link named), so B.2's where-used does not include C.1's assemblies.
    A number with no matching row keeps all its rows, so a Version written differently never empties the structure."""
    by_number: dict[str, list[dict]] = {}
    for row in rows:
        by_number.setdefault(_text(row, 'Number', 64), []).append(row)
    kept = []
    for number, group in by_number.items():
        revisions = wanted.get((direction, view, number))
        matching = [row for row in group if _text(row, 'Version', 64) in revisions] if revisions else group
        if revisions and not matching:
            log.warning('BOM %s: no %s row of %s matches revision %s; all its revisions are read.',
                        direction, view, number, ', '.join(sorted(revisions)))
        kept.extend(matching or group)
    return kept


def _structure_lines(item: dict) -> list[tuple[str, dict, dict]]:
    """(usage link key, child part, child item) for each line under one GetPartStructure item."""
    lines = []
    for child in item.get('Components') or []:
        part = child.get('Part') if isinstance(child, dict) else None
        if isinstance(part, dict) and contract.NUMBER.match(_text(part, 'Number', 64)):
            usage = _text(child.get('PartUse') or {}, 'ID', 200) or _text(child, 'PartUseId', 200)
            lines.append((f'usage:{usage}', part, child))
    return lines


async def collect(change_number: str, affected: list[dict], read_rows: RowReader, limits: BomLimits) -> dict[str, list]:
    """Parts, documents and links for one change. Reads the whole structure; stops only at the safety limit. Never raises for one batch."""
    entities: dict[str, dict] = {}
    relationships: dict[tuple, dict] = {}
    truncated = False

    def add_part(row: dict, view: str) -> str | None:
        nonlocal truncated
        record = _part_record(row, view)
        key = record['source_id']
        if key not in entities:
            if sum(1 for e in entities.values() if e['source_type'] == 'Part') >= limits.max_parts:
                truncated = True
                return None
            entities[key] = record
        return key

    def link(source_type: str, source: str, target: str, source_key: str, usage: dict | None = None) -> None:
        record = {'source_type': source_type, 'source_id': source, 'target_id': target, 'source_key': source_key[:256]}
        # A where-used read (up) names no usage link; keep the quantity a read down already gave this link.
        attributes = _usage_attributes(usage) or (relationships.get((source_type, source, target)) or {}).get('attributes')
        if attributes:
            record['attributes'] = attributes
        relationships[(source_type, source, target)] = record

    queue: deque[tuple[str, str, str, str]] = deque()   # number, view, direction, revision (Version) to follow

    async def read_structure(row: dict, root: str, view: str) -> bool:
        """The whole structure below one part in one GetPartStructure call. False when it cannot be used, so the
        caller reads down level by level instead."""
        oid = _text(row, 'ID', 200)
        if not contract.OID.match(oid):
            return False
        try:
            tool, args = contract.bom_by_oid(oid)
            items = await read_rows(tool, args)
        except Exception as exc:  # noqa: BLE001 - the level-by-level read still gives the structure
            log.warning('BOM structure of %s could not be read in one call (%s); reading it level by level.', root, type(exc).__name__)
            return False
        stack = [(root, item) for item in items if isinstance(item, dict)]
        while stack:
            parent, item = stack.pop()
            for link_key, part, child in _structure_lines(item):
                there = add_part(part, _view(part, view))
                if not there:
                    continue
                link('PartUse', parent, there, link_key if link_key.split(':', 1)[1] else f'{parent}>{there}', child.get('PartUse'))
                stack.append((there, child))
        return True
    for row in affected:
        if not isinstance(row, dict) or not contract.NUMBER.match(_text(row, 'Number', 64)):
            continue
        number = _text(row, 'Number', 64)
        if _is_part(row):
            view = _view(row, DEFAULT_VIEW)
            key = add_part(row, view)
            if key:
                link('AffectedObject', change_number, key, 'AffectedObjects')
                if not await read_structure(row, key, view):
                    queue.append((number, view, 'down', _text(row, 'Version', 64)))
                queue.append((number, view, 'up', _text(row, 'Version', 64)))
        elif _is_document(row):
            key = number
            entities[key] = {'source_type': 'Document', 'source_id': key,
                             'attributes': {'name': _text(row, 'Name', 512), 'revision': _text(row, 'Version', 64)}}
            link('AffectedObject', change_number, key, 'AffectedObjects')

    affected_parts = {(_text(r, 'Number', 64), _view(r, DEFAULT_VIEW)) for r in affected if isinstance(r, dict) and _is_part(r)}
    revisions_seen: dict[tuple[str, str], dict[str, dict]] = {}
    seen: set[tuple[str, str, str]] = set()
    while queue:
        # One level at a time: group the frontier by direction and view, and read it in batches.
        frontier: dict[tuple[str, str], list[str]] = {}
        wanted: dict[tuple[str, str, str], set[str]] = {}
        while queue:
            number, view, direction, revision = queue.popleft()
            if revision:
                wanted.setdefault((direction, view, number), set()).add(revision)
            if (number, view, direction) not in seen:
                seen.add((number, view, direction))
                frontier.setdefault((direction, view), []).append(number)
        for (direction, view), numbers in frontier.items():
            for start in range(0, len(numbers), limits.batch):
                tool, args = contract.parts_with_links(numbers[start:start + limits.batch], view, direction)
                try:
                    rows = await read_rows(tool, args)
                except Exception as exc:  # noqa: BLE001 - a batch that cannot be read leaves the rest of the structure intact
                    log.warning('BOM %s (%s view) batch of %d part(s) could not be read (%s); the structure is incomplete.',
                                direction, view, len(numbers[start:start + limits.batch]), type(exc).__name__)
                    continue
                for row in rows:
                    if (_text(row, 'Number', 64), view) in affected_parts and revision_of(_text(row, 'Version', 64)):
                        revisions_seen.setdefault((_text(row, 'Number', 64), view), {}).setdefault(revision_of(_text(row, 'Version', 64)), row)
                for row in _same_revision(rows, direction, view, wanted):
                    here = add_part(row, view)
                    if not here:
                        continue
                    for link_key, other, usage in _linked(row, direction, view):
                        other_view = _view(other, view)
                        there = add_part(other, other_view)
                        if not there:
                            continue
                        parent, child = (here, there) if direction == 'down' else (there, here)
                        link('PartUse', parent, child, link_key if link_key.split(':', 1)[1] else f'{parent}>{child}', usage)
                        queue.append((_text(other, 'Number', 64), other_view, direction, _text(other, 'Version', 64)))
    # Revision history of each affected part: every revision Windchill returned, newest DERIVED_FROM the one before.
    for (number, view), rows_by_revision in revisions_seen.items():
        ordered = sorted(rows_by_revision, key=_revision_order)
        keys = [add_part(rows_by_revision[revision], view) for revision in ordered]
        for older, newer in zip(keys, keys[1:]):
            if older and newer:
                link('Revision', newer, older, f'revision:{number}')
    return {'entities': list(entities.values()), 'relationships': list(relationships.values()), 'truncated': truncated}
