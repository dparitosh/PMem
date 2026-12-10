"""One record per Windchill change for the Changes inbox and the change workspace.

Joins what EIF already keeps about a change: the poller's change tracking (EIF CR, Change Control record, stage,
affected parts, attachments), the orchestrator's process entry (Windchill title, state, owner, EIF_STATUS written
back) and the outcome document in the outbox (decision, change order). Read only.

Stages (one vocabulary for every screen):
  New -> In review -> Approved -> Decided -> Closed, plus Needs attention.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

STAGES = ('New', 'In review', 'Approved', 'Decided', 'Closed')
STAGE_OF = {'recorded': 'New', 'awaiting_approval': 'In review', 'decision_started': 'Approved',
            'outcome_written': 'Decided', 'attached': 'Closed', 'needs_review': 'Needs attention'}
NEXT_ACTION = {
    'New': 'EIF is preparing the change request.',
    'In review': 'Review the impact and approve the change request.',
    'Approved': 'EIF is completing the engineering decision.',
    'Decided': 'The outcome is being written back to Windchill.',
    'Closed': 'Done: outcome and EIF attributes are in Windchill.',
    'Needs attention': 'EIF could not prepare this change; review it.',
}


def _state_path() -> Path:
    return Path(os.getenv('WINDCHILL_MCP_STATE_FILE', '').strip() or 'data/windchill/poller-state.json')


def load_state(path: Path | None = None) -> dict[str, Any]:
    path = path or _state_path()
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}


def _outcome(name: str | None) -> dict[str, Any]:
    outbox = os.getenv('WINDCHILL_OUTBOX_DIR', '').strip()
    if not outbox or not name or '/' in name or '\\' in name:
        return {}
    try:
        return json.loads((Path(outbox) / name).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def _record(number: str, item: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any]:
    stage = STAGE_OF.get(item.get('stage') or '', 'New')
    outcome = _outcome(item.get('outcome_file')) if item.get('outcome_file') else {}
    eif = outcome.get('eif') or {}
    return {
        'number': number,
        'title': entry.get('title') or '',
        'windchill_state': entry.get('state') or '',
        'owner': entry.get('owner') or '',
        'stage': stage,
        'stage_index': STAGES.index(stage) if stage in STAGES else -1,
        'next_action': NEXT_ACTION[stage],
        'eif_change_request': item.get('eif_change_request') or eif.get('change_request_number') or '',
        'eif_change_order': eif.get('change_order_number') or '',
        'change_control_record': item.get('processing_change_id') or '',
        'affected_parts': list(item.get('parts') or []),
        'eif_status': (entry.get('eif_attributes') or {}).get('status') or '',
        'attachments': list(item.get('attached') or []),
        'decision': outcome.get('decision') or None,
        'approvals': outcome.get('approvals') or [],
        'detail': item.get('detail') or '',
    }


def changes(state: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """One row per tracked Windchill change, newest stage work first (In review, then the rest)."""
    state = load_state() if state is None else state
    process = state.get('process') or {}
    rows = [_record(number, item, process.get(f'CR:{number}') or {}) for number, item in (state.get('changes') or {}).items()]
    order = {'Needs attention': 0, 'In review': 1, 'New': 2, 'Approved': 3, 'Decided': 4, 'Closed': 5}
    return sorted(rows, key=lambda r: (order.get(r['stage'], 9), r['number']))


def change(number: str, state: dict[str, Any] | None = None) -> dict[str, Any]:
    state = load_state() if state is None else state
    item = (state.get('changes') or {}).get(number)
    if item is None:
        raise LookupError(f'Windchill change {number} is not tracked by EIF.')
    return {**_record(number, item, (state.get('process') or {}).get(f'CR:{number}') or {}), 'stages': list(STAGES)}
