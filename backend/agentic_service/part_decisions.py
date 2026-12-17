"""Knowledge Companion answers about the decisions on a part, from the EIF decision records written for Windchill changes.

A question that names a part on those records (for example SHAFT-1500) and asks about its cause, decisions, fixes or
recommendations is answered from the same records as the Change Impact Assessment PDF: disposition, reason,
recommendation, next step and assigned reviewer of each change. Read only and never worded by a model, so the chat
and the PDF say the same thing."""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)
MAX_CHANGES = 8
TOPIC = re.compile(r'\b(caus\w*|root|why|decision\w*|disposition\w*|recommend\w*|options?|fix\w*|correct\w*|change control|'
                   r'resolv\w*|reviewer\w*|approv\w*|lessons?)\b', re.I)
DISPOSITION = {'needs_evidence': 'needs evidence (on hold)', 'review_required': 'passed to engineering review'}


def _outbox() -> Path | None:
    raw = os.getenv('WINDCHILL_OUTBOX_DIR', '').strip()
    return Path(raw) if raw else None


def latest_records(outbox: Path | None) -> dict[str, dict]:
    """The latest decision record per Windchill change (by EIF completion time). Unreadable files are skipped."""
    latest: dict[str, dict] = {}
    if not outbox or not outbox.is_dir():
        return latest
    for path in outbox.glob('*.json'):
        try:
            doc = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        number = str((doc.get('windchill') or {}).get('change_number') or '')
        if not number or doc.get('contract') != 'eif-windchill-outcome-v1':
            continue
        done = str((doc.get('eif') or {}).get('completed_at') or '')
        if number not in latest or done > str((latest[number].get('eif') or {}).get('completed_at') or ''):
            latest[number] = doc
    return latest


def _parts(doc: dict) -> set[str]:
    return {str(p.get('number')).upper() for p in ((doc.get('linked_quality') or {}).get('change') or {}).get('parts') or [] if p.get('number')}


def named_part(question: str, records: dict[str, dict]) -> str | None:
    known = set().union(*(_parts(d) for d in records.values())) if records else set()
    for part in sorted(known, key=len, reverse=True):
        if re.search(rf'(?<![\w-]){re.escape(part)}(?![\w-])', question, re.I):
            return part
    return None


def _reviewer(number: str, doc: dict, state: dict) -> str:
    if any(a.get('automatic') is False for a in doc.get('approvals') or []):
        people = sorted({str(a.get('by')) for a in doc['approvals'] if a.get('automatic') is False and a.get('by')})
        return f"Reviewed in EIF by {', '.join(people)}."
    owner = ((doc.get('linked_quality') or {}).get('change') or {}).get('owner') or \
        ((state.get('process') or {}).get(f'CR:{number}') or {}).get('owner')
    return f'Assigned reviewer: {owner} (Windchill owner); review pending.' if owner else 'No person has reviewed it yet.'


def _change_text(number: str, doc: dict, state: dict) -> str:
    change, decision = (doc.get('linked_quality') or {}).get('change') or {}, doc.get('decision') or {}
    title = f" - {change['title']}" if change.get('title') else ''
    recommendation = decision.get('recommendation')
    if isinstance(recommendation, dict):
        recommendation = ', '.join(recommendation.get('preferred_option_iris') or []) or None
    lines = [f"Change {number}{title} (Windchill state {change.get('state') or 'not read'}, assessed {str((doc.get('eif') or {}).get('completed_at'))[:10]}).",
             f"Disposition: {DISPOSITION.get(decision.get('disposition'), decision.get('disposition') or 'not recorded')}. {decision.get('summary') or ''}".strip(),
             f"Why: {decision.get('rationale') or 'not recorded'}",
             f"Recommendation: {recommendation or 'none recorded'}",
             f"Next step: {decision.get('next_action') or 'not recorded'}",
             _reviewer(number, doc, state)]
    return '\n'.join(lines)


def answer(question: str, state: dict, lessons=None) -> dict[str, Any] | None:
    """The Companion's answer, or None when the question names no part on a decision record or asks about something else."""
    if not TOPIC.search(question):
        return None
    records = latest_records(_outbox())
    part = named_part(question, records)
    if not part:
        return None
    mine = sorted(((n, d) for n, d in records.items() if part in _parts(d)),
                  key=lambda item: str((item[1].get('eif') or {}).get('completed_at') or ''), reverse=True)
    held = sum(1 for _, d in mine if (d.get('decision') or {}).get('disposition') == 'needs_evidence')
    review = sum(1 for _, d in mine if (d.get('decision') or {}).get('disposition') == 'review_required')
    approved = [] if lessons is None else lessons([part])
    summary = (f"{len(mine)} Windchill change{'s' if len(mine) != 1 else ''} on {part} {'have' if len(mine) != 1 else 'has'} an EIF decision record: "
               f"{held} on hold for missing evidence, {review} passed to engineering review. "
               'The cause is taken as proven only when a linked test confirms it; a fix is chosen only by a reviewer. '
               + (f'Approved lessons for {part}: {len(approved)}.' if approved else f'No approved lesson exists for {part} yet.'))
    evidence = [{'resource_id': 'windchill:decisions:' + part, 'label': f'Decision records on {part}', 'description': summary,
                 'source': 'windchill-decision-records', 'evidence_type': 'application_record'}]
    evidence += [{'resource_id': f'windchill:decision:CR:{n}', 'label': f'EIF decision record for change {n}', 'description': _change_text(n, d, state),
                  'source': 'windchill-decision-records', 'evidence_type': 'application_record'} for n, d in mine[:MAX_CHANGES]]
    more = [f'{len(mine) - MAX_CHANGES} older change records are not listed.'] if len(mine) > MAX_CHANGES else []
    text = '\n\n'.join([*(f"{e['description']} [evidence:{e['resource_id']}]" for e in evidence), *more])
    return {'status': 'grounded', 'answerable': True, 'response': text, 'evidence': evidence, 'sources': ['windchill-decision-records'],
            'retrieval': {'answer_scope': 'windchill_decision_records', 'semantic_entailment_verified': False},
            'generation': {'enabled': False, 'status': 'not_requested'}}
