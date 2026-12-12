"""Names of the change outcome files, and whether Windchill really holds them.

Every different outcome gets its own file name, so a name always means one content: the first is
<change>-<iteration>.json, a redone decision for the same iteration is -r2, -r3 and so on. Windchill keeps every file
it is given and renames a repeated name itself (file-1.json), so a name is never sent twice on purpose.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from . import contract, event_sync

REVISION = re.compile(r'-r(\d+)$')
BATCH = 25   # records per Windchill query


def revision_of(stem: str) -> int:
    match = REVISION.search(stem)
    return int(match.group(1)) if match else 1


def stem_for(outbox: Path, base: str, digest: str) -> str:
    """The file stem for this content: the latest one when it already holds it, else the next free revision."""
    latest, number = '', 1
    while True:
        stem = base if number == 1 else f'{base}-r{number}'
        path = outbox / f'{stem}.json'
        if not path.is_file():
            break
        latest, number = stem, number + 1
        latest_digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return latest if latest and latest_digest == digest else stem


def holds(attachments: list[dict[str, Any]], name: str, size: int | None = None) -> bool:
    """True when the attachment list has this file: the same size (when given), under its name or Windchill's numbered copy of it."""
    stem, _, suffix = name.rpartition('.')
    same = re.compile(rf'{re.escape(stem)}(-\d+)?\.{re.escape(suffix)}')
    return any(same.fullmatch(str(a.get('FileName') or '')) and size in (None, a.get('FileSize')) for a in attachments if isinstance(a, dict))


async def attachments(mcp_url: str, numbers: list[str], headers: dict[str, str], transport=None,
                      kind: str = 'CR') -> dict[str, list[dict[str, Any]]]:
    """Attachments per change request or CAPA that exists in Windchill. A number that is missing from the result was not found."""
    found: dict[str, list[dict[str, Any]]] = {}
    for start in range(0, len(numbers), BATCH):
        tool, args = contract.record_attachments(numbers[start:start + BATCH], kind)
        for row in await event_sync.read_all(mcp_url, tool, args, headers, transport):
            found[str(row.get('Number') or '')] = list(row.get('Attachments') or [])
    return found
