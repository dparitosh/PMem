"""Live, read-only lookup of Windchill parts and their BOM, for questions asked in EIF.

Reads with wc_query on ProdMgmt/Parts (GET only). Nothing is stored, approved or written: the graph still receives
parts only through a change (bom_sync.py).
"""
from __future__ import annotations

import os
import re
from typing import Any, Mapping

from . import bom_sync, contract, event_sync, poller

MAX_TERMS = 5
MAX_ROWS = 500      # rows returned for one BOM
MAX_LEVELS = 20
TERM = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*')


class InvalidLookup(ValueError):
    """The request cannot be read as a part search or part number."""


class PartNotFound(InvalidLookup):
    """Windchill has no such part, or not in that view."""


async def reader(env: Mapping[str, str] = os.environ) -> bom_sync.RowReader:
    """Row reader with the same gateway settings and credentials as the poller."""
    settings = poller.Settings.from_env(env)
    provider = poller.build_token_provider(env)
    if provider is None:
        raise poller.SettingsError('No Windchill credential is configured.')
    headers = settings.mcp_headers(await provider())

    async def read(tool: str, args: dict) -> list[dict[str, Any]]:
        return await event_sync.read_all(settings.mcp_url, tool, args, headers)
    return read


def _record(row: dict, **extra: Any) -> dict[str, Any]:
    state = row.get('State')
    display = state.get('Display') if isinstance(state, dict) else ''
    unit = row.get('DefaultUnit')
    record = {'partNumber': bom_sync._text(row, 'Number', 64), 'name': bom_sync._text(row, 'Name', 512), 'type': 'Part',
              'revision': bom_sync._text(row, 'Version', 64), 'status': display or bom_sync._text(row, 'State', 64),
              'view': bom_sync._text(row, 'View', 40), 'dataOrigin': bom_sync._text(row, 'EIF_DATA_ORIGIN') or 'Windchill'}
    if 'quantity' in extra and isinstance(unit, dict):
        record['unit'] = unit.get('Display') or unit.get('Value') or ''
    return {**extra, **record}


async def search(query: str, limit: int, read: bom_sync.RowReader) -> dict[str, Any]:
    """Parts whose number or name contains every search word, one row per view."""
    terms = list(dict.fromkeys(TERM.findall(str(query or ''))))
    if not 0 < len(terms) <= MAX_TERMS:
        raise InvalidLookup(f'Enter 1 to {MAX_TERMS} search words or a part number.')
    # One extra row tells whether there are more.
    rows = await read(*contract.parts_containing(terms, limit + 1))
    return {'results': [_record(row) for row in rows[:limit]], 'source': 'Windchill (live)',
            'view': {'type': 'windchill-parts', 'truncated': len(rows) > limit}}


async def bom(number: str, view: str, read: bom_sync.RowReader) -> dict[str, Any]:
    """The whole structure below one part, top-down, with level, parent and quantity. Each part is read in its own view."""
    found = await read(*contract.part_views(number))
    views = [bom_sync._view(row, '') for row in found]
    if not found:
        raise PartNotFound(f'Part {number} was not found in Windchill.')
    if view:
        chosen = next((v for v in views if v.lower() == view.strip().lower()), None)
        if chosen is None:
            raise PartNotFound(f'Part {number} has no {view} view in Windchill. Available: {", ".join(v for v in views if v) or "none"}.')
    else:
        chosen = bom_sync.DEFAULT_VIEW if bom_sync.DEFAULT_VIEW in views else next((v for v in views if v), bom_sync.DEFAULT_VIEW)
    top = found[views.index(chosen)] if chosen in views else found[0]
    number = bom_sync._text(top, 'Number', 64)

    # Read one level at a time, in batches, each part once.
    children: dict[tuple[str, str], list[tuple[dict, dict]]] = {}
    frontier, truncated = [(number, chosen)], False
    for _ in range(MAX_LEVELS):
        following: dict[tuple[str, str], None] = {}
        for at in dict.fromkeys(v for _, v in frontier):
            numbers = [n for n, v in frontier if v == at]
            for start in range(0, len(numbers), bom_sync.BATCH):
                for row in await read(*contract.parts_with_links(numbers[start:start + bom_sync.BATCH], at, 'down')):
                    uses = [(link, link['Uses']) for link in row.get('Uses') or []
                            if isinstance(link, dict) and isinstance(link.get('Uses'), dict)
                            and contract.NUMBER.match(bom_sync._text(link['Uses'], 'Number', 64))]
                    children[(bom_sync._text(row, 'Number', 64), at)] = uses
                    following.update(dict.fromkeys((bom_sync._text(part, 'Number', 64), bom_sync._view(part, at)) for _, part in uses))
        frontier = [key for key in following if key not in children]
        if not frontier:
            break
        if len(children) + len(frontier) > MAX_ROWS:
            truncated = True
            break
    else:
        truncated = True

    rows: list[dict[str, Any]] = []

    def walk(key: tuple[str, str], level: int, path: tuple) -> None:
        nonlocal truncated
        for link, part in sorted(children.get(key, []), key=lambda pair: pair[0].get('LineNumber') or 0):
            child = (bom_sync._text(part, 'Number', 64), bom_sync._view(part, key[1]))
            if len(rows) >= MAX_ROWS:
                truncated = True
                return
            rows.append(_record(part, level=level, parent=key[0], quantity=link.get('Quantity')))
            if child not in path:          # a cyclic structure is listed once, not followed forever
                walk(child, level + 1, (*path, child))

    walk((number, chosen), 1, ((number, chosen),))
    return {'part': _record(top), 'results': rows, 'source': 'Windchill (live)',
            'view': {'type': 'windchill-bom', 'name': chosen, 'available': [v for v in views if v], 'truncated': truncated}}
