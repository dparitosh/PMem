"""Saved analyses in a JSON file (EI_STATE_FILE). Written atomically; one lock per process."""
from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
PATH = Path(os.environ.get('EI_STATE_FILE', REPO / 'data' / 'engineering-investigation' / 'analyses.json'))
_LOCK = threading.Lock()


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _read() -> dict[str, dict[str, Any]]:
    if not PATH.is_file():
        return {}
    return json.loads(PATH.read_text(encoding='utf-8'))


def _write(items: dict[str, dict[str, Any]]) -> None:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix('.tmp')
    tmp.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding='utf-8')
    os.replace(tmp, PATH)


def create(record: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        items = _read()
        record = {'id': f'ia-{uuid.uuid4().hex[:12]}', **record}
        items[record['id']] = record
        _write(items)
    return record


def update(analysis_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        items = _read()
        if analysis_id not in items:
            raise LookupError('Unknown analysis.')
        items[analysis_id] = {**items[analysis_id], **changes}
        _write(items)
    return items[analysis_id]


def delete(analysis_id: str) -> None:
    with _LOCK:
        items = _read()
        if analysis_id not in items:
            raise LookupError('Unknown analysis.')
        del items[analysis_id]
        _write(items)


def get(analysis_id: str) -> dict[str, Any]:
    items = _read()
    if analysis_id not in items:
        raise LookupError('Unknown analysis.')
    return items[analysis_id]


def list_items() -> list[dict[str, Any]]:
    return sorted(_read().values(), key=lambda r: r.get('updated_at', ''), reverse=True)
