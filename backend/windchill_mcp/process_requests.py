"""Requests from people to process one Windchill record: EIF's services queue them here, the running poller takes them.

The poller owns its state file, so a request is one line in process-requests.jsonl next to it. Nothing is run or written
by queueing; the poller starts the agent on its next cycle, if the record is still in the state that was confirmed."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from . import contract, orchestrator

log = logging.getLogger('eif.windchill_requests')
FIELDS = ('kind', 'number', 'agent', 'by', 'at')


def queue_file(state_file: Path) -> Path:
    return Path(state_file).with_name('process-requests.jsonl')


def _valid(item: Any) -> bool:
    return (isinstance(item, dict) and all(isinstance(item.get(k), str) and item[k] for k in FIELDS)
            and any(r.kind == item['kind'] and r.agent == item['agent'] for r in orchestrator.RULES)
            and bool(contract.NUMBER.match(item['number'])))


def _read(path: Path) -> list[dict]:
    try:
        lines = path.read_text(encoding='utf-8').splitlines()
    except FileNotFoundError:
        return []
    items = []
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            item = None
        if _valid(item):
            items.append({k: item[k] for k in FIELDS})
        elif line.strip():
            log.warning('One processing request was not readable and is ignored.')
    return items


def submit(state_file: Path, kind: str, number: str, agent: str, by: str) -> dict:
    item = {'kind': kind, 'number': number, 'agent': agent, 'by': by[:128], 'at': orchestrator.now()}
    if not _valid(item):
        raise ValueError('The processing request is not valid.')
    with queue_file(state_file).open('a', encoding='utf-8') as handle:
        handle.write(json.dumps(item) + '\n')
    return item


def pending(state_file: Path, state: dict, kind: str, number: str) -> dict | None:
    """The request for this record that is queued, or that the poller has taken and not finished (its state is saved
    with the request at the start of a cycle and without it at the end)."""
    key = f'{kind}:{number}'
    path = queue_file(state_file)
    queued = [i for p in (path, path.with_suffix('.taken')) for i in _read(p) if f"{i['kind']}:{i['number']}" == key]
    return (queued or [None])[-1] or (state.get('process_requests') or {}).get(key)


def take(state_file: Path, state: dict) -> Path | None:
    """Move queued requests into the poller's state. The caller saves the state, then removes the returned file, so a
    stop in between loses nothing."""
    path, taken = queue_file(state_file), queue_file(state_file).with_suffix('.taken')
    if not taken.exists():   # left over from a stop: read that one first
        try:
            path.replace(taken)
        except FileNotFoundError:
            return None
    for item in _read(taken):
        state.setdefault('process_requests', {})[f"{item['kind']}:{item['number']}"] = item
        log.info('%s %s: processing requested by %s.', item['kind'], item['number'], item['by'])
    return taken
