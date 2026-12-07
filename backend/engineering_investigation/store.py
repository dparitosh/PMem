"""Saved analyses in a JSON file (EI_STATE_FILE).

Every change is a read-check-write under two locks: a thread lock for this process and an exclusive file lock
(`<file>.lock`) for other processes. Writes go to a unique temporary file and then replace the store atomically.
An unreadable store is reported as StoreUnavailable and is never overwritten.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

REPO = Path(__file__).resolve().parents[2]
PATH = Path(os.environ.get('EI_STATE_FILE', REPO / 'data' / 'engineering-investigation' / 'analyses.json'))
_LOCK = threading.Lock()


class StoreUnavailable(RuntimeError):
    """The saved analyses file cannot be read. It is left unchanged."""


class Conflict(Exception):
    """The analysis is not in a state that allows this change (maps to 409)."""


class Rejected(Exception):
    """The request does not fit this analysis (maps to 422)."""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _read() -> dict[str, dict[str, Any]]:
    if not PATH.is_file():
        return {}
    try:
        items = json.loads(PATH.read_text(encoding='utf-8'))
    except (ValueError, OSError) as exc:
        raise StoreUnavailable('The saved engineering analyses file cannot be read, so nothing was changed. '
                               'Restore it from a backup or repair it, then try again.') from exc
    if not isinstance(items, dict):
        raise StoreUnavailable('The saved engineering analyses file has an unexpected format, so nothing was changed.')
    return items


def _write(items: dict[str, dict[str, Any]]) -> None:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_name(f'{PATH.name}.{uuid.uuid4().hex}.tmp')
    try:
        tmp.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, PATH)
    finally:
        if tmp.exists():
            tmp.unlink()


@contextmanager
def _exclusive() -> Iterator[None]:
    """Exclusive across threads and processes for the store file."""
    with _LOCK:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(PATH.with_name(PATH.name + '.lock'), 'a+b') as handle:
            if os.name == 'nt':
                import msvcrt  # noqa: PLC0415
                while True:
                    handle.seek(0)
                    try:
                        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                        break
                    except OSError:
                        time.sleep(0.05)
                try:
                    yield
                finally:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl  # noqa: PLC0415
                fcntl.flock(handle, fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(handle, fcntl.LOCK_UN)


def modify(analysis_id: str, mutate: Callable[[dict[str, Any]], tuple[dict[str, Any], Any]]) -> tuple[dict[str, Any], Any]:
    """Apply `mutate` to the stored record inside one exclusive section.

    `mutate(record)` returns (changes, extra). It may raise Conflict, Rejected or any error; nothing is written then.
    Returns (updated record, extra).
    """
    with _exclusive():
        items = _read()
        if analysis_id not in items:
            raise LookupError('Unknown analysis.')
        changes, extra = mutate(dict(items[analysis_id]))
        if changes:
            items[analysis_id] = {**items[analysis_id], **changes}
            _write(items)
        return items[analysis_id], extra


def create(record: dict[str, Any]) -> dict[str, Any]:
    with _exclusive():
        items = _read()
        record = {'id': f'ia-{uuid.uuid4().hex[:12]}', **record}
        items[record['id']] = record
        _write(items)
    return record


def delete(analysis_id: str) -> None:
    with _exclusive():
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
