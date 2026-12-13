"""One record per Windchill change for the Changes inbox and the change workspace.

Joins what EIF already keeps about a change: the poller's change tracking (EIF CR, Change Control record, stage,
affected parts, attachments), the orchestrator's process entry (Windchill title, state, owner, EIF_STATUS written
back) and the outcome document in the outbox (decision, change order). Read only.

Stages (one vocabulary for every screen):
  New -> In review -> Approved -> Decided -> Closed, plus Needs attention.
"""
from __future__ import annotations

import logging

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
        'decided_at': eif.get('completed_at') or '',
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
    from backend.windchill_mcp import disposition  # noqa: PLC0415
    outcome = _outcome(item.get('outcome_file')) if item.get('outcome_file') else {}
    return {**_record(number, item, (state.get('process') or {}).get(f'CR:{number}') or {}), 'stages': list(STAGES),
            'disposition_analysis': disposition.analyse(outcome),   # older results have none stored; it is derived from them
            'linked_quality': outcome.get('linked_quality') or None}   # None: the result was written before EIF read the linked records


def _analysis_summary(stored: dict[str, Any] | None) -> dict[str, Any] | None:
    """EIF's root cause analysis of a quality record: the confirmed text first, else the agent's selected causes."""
    if not stored:
        return None
    analysis = stored.get('analysis') or {}
    causes = {c.get('id'): c.get('statement') for c in analysis.get('causes') or [] if isinstance(c, dict)}
    confirmation = stored.get('confirmation') or {}

    def pick(key):
        return confirmation.get(key) or causes.get(analysis.get(key)) or None
    return {'accepted': bool(stored.get('accepted')), 'confirmed': bool(confirmation),
            'problem': (analysis.get('problem_statement') or {}).get('text'),
            'occurrence_cause': pick('occurrence_cause'), 'escape_point': pick('escape_point'),
            'causes': len(causes), 'created_at': stored.get('created_at')}


def investigation_for(number: str, data: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The Engineering ODS investigation recorded for a Windchill change (a scenario change with windchillChange=number):
    options checked against the requirements, the evaluated and recorded decision, rule checks and evidence."""
    from . import change_investigation  # noqa: PLC0415
    try:
        sources = [data] if data else change_investigation.datasets()
    except (LookupError, OSError, ValueError, change_investigation.SourceUnavailable) as exc:
        logging.getLogger(__name__).warning('The investigation of change %s could not be read (%s).', number, type(exc).__name__)
        return None
    change_id, data = next(((rid, source) for source in sources for rid, rec in source['records'].items()
                            if rec.get('class') == 'Change' and rec.get('windchillChange') == number), (None, None))
    if not change_id:
        return None
    result = change_investigation.resolve(change_id, data)
    return {'change': change_id, 'title': result['change_order']['title'], 'reason': result['change_order']['reason'],
            'evidence_mode': result['evidence_mode'], 'engine_choice': result['engine_choice'], 'recorded_decision': result['recorded_decision'],
            'options': result['options'], 'rules': result['rules'], 'evidence': result['evidence'], 'findings': result['findings'],
            'affected_items': [{'id': i['id'], 'change_type': i['change_type'], 'old': i['old'], 'new': i['new']} for i in result['affected_items']],
            'configuration': result['configuration']}


async def assessment(number: str, read_rows, analysis_lookup=None, state: dict[str, Any] | None = None) -> dict[str, Any]:
    """Impact (where-used up to the top assemblies, direct children) and the quality records on the same parts.
    read_rows(tool, args) reads Windchill; analysis_lookup(kind, number) returns EIF's stored RCA analysis, if any."""
    from backend.windchill_mcp import rca_evidence  # noqa: PLC0415
    from . import solution_agent  # noqa: PLC0415
    state = load_state() if state is None else state
    base = change(number, state)
    parts = base['affected_parts']
    try:
        bom = await solution_agent.structure(read_rows, parts) if parts else {'where_used': {}, 'children': {}, 'all_parts': []}
    except Exception as exc:  # noqa: BLE001 - any transport or MCP failure: the impact cannot be shown
        raise rca_evidence.SourceUnavailable(f'Windchill product structure could not be read: {exc}') from exc
    tops = sorted({chain[-1] for chains in bom['where_used'].values() for chain in chains if len(chain) > 1})
    impact = [{'part': p, 'used_in': [chain[1:] for chain in bom['where_used'].get(p, []) if len(chain) > 1],
               'children': bom['children'].get(p, [])} for p in parts]
    process = state.get('process') or {}
    related, gaps = [], []
    wanted = set(parts)
    for kind in rca_evidence.KINDS:
        try:
            rows = await read_rows('wc_query', rca_evidence.list_query(kind, 200))
        except Exception:  # noqa: BLE001 - one unreadable type leaves the others listed
            gaps.append(f'{rca_evidence.KINDS[kind][2]} records could not be read.')
            continue
        for row in rows:
            shared = sorted(wanted & {i['number'] for i in rca_evidence.affected(row)})
            if not shared:
                continue
            rec_number = rca_evidence._v(row.get('Number'))
            entry = process.get(f'{kind}:{rec_number}') or {}
            stored = None
            if analysis_lookup:
                try:
                    stored = analysis_lookup(kind, rec_number)
                except Exception:  # noqa: BLE001 - the store is optional here
                    stored = None
            related.append({'kind': kind, 'kind_label': rca_evidence.KINDS[kind][2], 'number': rec_number,
                            'title': rca_evidence._v(row.get('Name')), 'state': rca_evidence._v(row.get('State')),
                            'shared_parts': shared, 'eif_status': entry.get('detail') or '',
                            'reports': list(entry.get('eif_attached') or []), 'analysis': _analysis_summary(stored)})
    return {'number': number, 'affected_parts': parts, 'impact': impact, 'top_assemblies': tops,
            'parts_in_scope': bom['all_parts'], 'related': related, 'gaps': gaps, 'investigation': investigation_for(number),
            'lessons': lessons_for_parts(parts)}


def lessons_for_parts(parts: list[str]) -> list[dict[str, Any]]:
    """Approved lessons (learning agent, quality-reviewed at CR Resolved / CAPA Closure) on these parts. Empty when
    none are approved or the lesson store cannot be read; a lesson is evidence to weigh, never a decision."""
    from . import summary_agent  # noqa: PLC0415
    try:
        items = summary_agent.Store().lessons_for(list(parts or []))
    except Exception as exc:  # noqa: BLE001 - no lesson store: the assessment stands without lessons
        logging.getLogger(__name__).warning('Approved lessons could not be read (%s); shown without lessons.', type(exc).__name__)
        return []
    return [{'part': x.get('part'), 'lesson': x.get('lesson'), 'source': x.get('source'),
             'approved_by': x.get('approved_by'), 'approved_at': x.get('approved_at')} for x in items if isinstance(x, dict)][:20]
