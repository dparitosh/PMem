"""Windchill parts and BOM links as CEIM source records, for the graph.

For each part a change affects, the whole structure is read: the parts it uses (down) and the parts that use it (up,
where used), to the top and bottom, with no level or view settings. Each level is read in batches (BATCH parts per
wc_query on ProdMgmt/Parts, GET only), and each part stays in the view of its own version, e.g. "B.2 (Design)". The records go into the change's PLM event, so
they reach the graph through the same governed path as the change: validation, approval in Change Control, then
publication. Nothing is written to Windchill.

Records (mapping pack data/ceim/mapping-packs/windchill.json):
- Part        source_id = Windchill number   name, part_number, revision, state, view
- Document    source_id = Windchill number   name, revision (affected documents such as operations)

Identifiers are Windchill's own numbers (SHAFT-1500, OP-020), so EIF and Windchill name an object the same way. A part
has one number across views; the first view read (the affected part's own) is kept and recorded in `view`.
- PartUse     parent part HAS_PART child part, one per Windchill usage link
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


def part_id(number: str, view: str = '') -> str:
    """The Windchill part number. The view is an attribute, not part of the identifier."""
    return number


def _part_record(row: dict, view: str) -> dict:
    number = _text(row, 'Number', 64)
    return {'source_type': 'Part', 'source_id': part_id(number, view),
            'attributes': {'name': _text(row, 'Name', 512), 'part_number': number, 'revision': _text(row, 'Version', 64),
                           'state': _text(row, 'State', 64), 'view': view}}


def _is_part(row: dict) -> bool:
    return _text(row, 'ObjectType') == 'Part' or ':wt.part.WTPart:' in _text(row, 'ID')


def _is_document(row: dict) -> bool:
    return _text(row, 'ObjectType') == 'Document' or ':wt.doc.WTDocument:' in _text(row, 'ID')


def _linked(row: dict, direction: str, view: str) -> list[tuple[str, dict]]:
    """(link key, other part) pairs. Down: Windchill usage links, each naming the child part. Up: the parent parts
    themselves, kept only in the same view (a part is used in each view's structure separately)."""
    pairs = []
    if direction == 'down':
        for link in row.get('Uses') or []:
            child = link.get('Uses') if isinstance(link, dict) else None
            if isinstance(child, dict) and contract.NUMBER.match(_text(child, 'Number', 64)):
                pairs.append((f"usage:{_text(link, 'ID', 200)}", child))
    else:
        for parent in row.get('UsedBy') or []:
            if isinstance(parent, dict) and contract.NUMBER.match(_text(parent, 'Number', 64)) and _view(parent, view) == view:
                pairs.append((f"usedby:{_text(parent, 'ID', 200)}", parent))
    return pairs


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

    def link(source_type: str, source: str, target: str, source_key: str) -> None:
        relationships[(source_type, source, target)] = {'source_type': source_type, 'source_id': source,
                                                        'target_id': target, 'source_key': source_key[:256]}

    queue: deque[tuple[str, str, str, int]] = deque()
    for row in affected:
        if not isinstance(row, dict) or not contract.NUMBER.match(_text(row, 'Number', 64)):
            continue
        number = _text(row, 'Number', 64)
        if _is_part(row):
            view = _view(row, DEFAULT_VIEW)
            key = add_part(row, view)
            if key:
                link('AffectedObject', change_number, key, 'AffectedObjects')
                queue.append((number, view, 'down', 0))
                queue.append((number, view, 'up', 0))
        elif _is_document(row):
            key = number
            entities[key] = {'source_type': 'Document', 'source_id': key,
                             'attributes': {'name': _text(row, 'Name', 512), 'revision': _text(row, 'Version', 64)}}
            link('AffectedObject', change_number, key, 'AffectedObjects')

    seen: set[tuple[str, str, str]] = set()
    while queue:
        # One level at a time: group the frontier by direction and view, and read it in batches.
        frontier: dict[tuple[str, str], list[str]] = {}
        while queue:
            number, view, direction, _ = queue.popleft()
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
                    here = add_part(row, view)
                    if not here:
                        continue
                    for link_key, other in _linked(row, direction, view):
                        other_view = _view(other, view)
                        there = add_part(other, other_view)
                        if not there:
                            continue
                        parent, child = (here, there) if direction == 'down' else (there, here)
                        link('PartUse', parent, child, link_key if link_key.split(':', 1)[1] else f'{parent}>{child}')
                        queue.append((_text(other, 'Number', 64), other_view, direction, 0))
    return {'entities': list(entities.values()), 'relationships': list(relationships.values()), 'truncated': truncated}
