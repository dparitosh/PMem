"""Escape point (why a defect was not caught): EIF proposes, a quality reviewer confirms, then it is evidence.

The decision gate needs an escape-point finding before it recommends a permanent correction. A finding the agent
wrote itself must not satisfy that gate, so a proposal is never evidence. Only a confirmation, recorded with the
reviewer's identity, time and the exact text, adds the record EIF-ESCAPE-<case> to the investigation's findings.

The proposal is deterministic: it names the out-of-tolerance or failed occurrence evidence the investigation
already cites and states that it was not stopped before release. The reviewer edits or replaces the wording.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any

FAILED = re.compile(r'out of tolerance|out-of-tolerance|\bfail|reject|nonconform|non-conform|exceed', re.I)
CASE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,100}$')
MIN_TEXT, MAX_TEXT = 10, 1000


def evidence_id(case_id: str) -> str:
    return f'EIF-ESCAPE-{case_id}'


def propose(result: dict[str, Any]) -> dict[str, Any]:
    """{text, basis, digest} from the occurrence evidence, or {text: None, reason} when there is nothing to cite."""
    occurrence = set((result.get('findings') or {}).get('occurrence_cause') or [])
    evidence = [e for e in result.get('evidence') or [] if e.get('id') in occurrence]
    failed = [e for e in evidence if FAILED.search(str(e.get('result') or ''))]
    if not failed:
        return {'text': None, 'basis': [], 'reason': 'No failed or out-of-tolerance occurrence evidence to cite.'}
    first = failed[0]
    lot = f" on lot {first['lot'].split(':')[-1]}" if first.get('lot') else ''
    value = f" ({first['value']}, {first['result']})" if first.get('value') else f" ({first['result']})"
    # States only what the evidence shows; which check missed it is the reviewer's to add (see 'question').
    text = f"{first.get('title') or first['id']}{lot}{value} was not stopped before release."
    basis = sorted(e['id'] for e in failed)
    return {'text': text, 'basis': basis, 'digest': _digest({'text': text, 'basis': basis}),
            'question': 'Which inspection, test or review should have caught it, and why did it not?'}


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def confirmation_record(case_id: str, text: str, actor: str, proposal: dict[str, Any], note: str = '') -> dict[str, Any]:
    if not CASE.match(case_id or ''):
        raise ValueError('Invalid case id.')
    clean = ' '.join(str(text or '').split())
    if clean.lower().startswith('escape point:'):
        clean = clean[len('escape point:'):].strip()
    if not MIN_TEXT <= len(clean) <= MAX_TEXT:
        raise ValueError(f'The escape point must be {MIN_TEXT} to {MAX_TEXT} characters.')
    return {'case_id': case_id, 'evidence_id': evidence_id(case_id), 'text': clean,
            'confirmed_by': actor, 'confirmed_at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
            'review_note': ' '.join(str(note or '').split())[:500],
            'edited': clean != (proposal.get('text') or ''), 'proposal_basis': proposal.get('basis') or [],
            'proposal_digest': proposal.get('digest')}


def apply(result: dict[str, Any], confirmation: dict[str, Any] | None) -> dict[str, Any]:
    """The investigation with the proposal shown and, only when confirmed, the escape point added as evidence."""
    out = {**result, 'escape_point': {'proposal': propose(result), 'confirmation': confirmation}}
    if not confirmation:
        return out
    eid = confirmation['evidence_id']
    findings = dict(out.get('findings') or {})
    findings['escape_point'] = sorted(set(findings.get('escape_point') or []) | {eid})
    record = {'id': eid, 'title': 'Escape point (confirmed by quality)', 'class': 'EscapePointFinding', 'lot': None,
              'value': confirmation['text'], 'result': f"confirmed by {confirmation['confirmed_by']} at {confirmation['confirmed_at']}"}
    out['findings'] = findings
    out['evidence'] = [*[e for e in out.get('evidence') or [] if e.get('id') != eid], record]
    return out


class Store:
    """Confirmations by case id (PostgreSQL, namespace change_investigation_escape_points)."""

    def __init__(self) -> None:
        from backend.mesh_store import PostgresRegistry
        self.registry = PostgresRegistry('change_investigation_escape_points')

    def get(self, case_id: str) -> dict[str, Any] | None:
        return self.registry.get(f'case:{case_id}')

    def put(self, record: dict[str, Any]) -> None:
        self.registry.put(f"case:{record['case_id']}", record)
