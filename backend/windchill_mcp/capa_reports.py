"""PDF reports attached to a Windchill CAPA: the investigation outcome (RCA agent) and the solution options
(solution recommendation agent). Same quality-record layout as the change outcome (outcome_pdf)."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from . import outcome_pdf


def _fingerprint(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def record_label(record: dict) -> str:
    """'Nonconformance', 'Problem report' or 'CAPA' from the analysed record's kind (NC, PR, CAPA or a spelled-out kind)."""
    from .rca_evidence import KINDS
    kind = str(record.get('kind') or '').strip()
    if kind.upper() in KINDS:
        return KINDS[kind.upper()][2]
    for _, _, label in KINDS.values():
        if kind.lower() == label.lower():
            return label
    return kind.capitalize() if kind else 'CAPA'


def _gaps(items: list) -> str | None:
    """Gaps as one text, each ending once with a full stop (no '.;')."""
    parts = [str(g).strip().rstrip('.;') for g in items if str(g).strip()]
    return ' '.join(p + '.' for p in parts) or None


def _meta(title: str, kind: str, record: dict, number: str, prepared_by: str, approved_by: str, fingerprint: str) -> dict[str, str]:
    return {'title': title, 'record_number': f'EIF-{kind}-{number}-{fingerprint[:8]}', 'prepared_by': prepared_by,
            'approved_in': 'EIF agentic orchestration' if approved_by else 'Not yet approved: agent draft',
            'note': f"Advisory record - uncontrolled when printed. {f'Approved by {approved_by}' if approved_by else 'Agent draft, not yet reviewed'}; the EIF record is the record of truth.", 'reference': f'Windchill {record_label(record)} {number}',
            'eif_reference': str(record.get('title') or '')[:60], 'fingerprint': fingerprint}


def _review(decision: dict, verb: str) -> list[tuple]:
    """The reviewer and date, or plainly that there is none. A reviewed report has its own file name, so it is attached
    next to the draft it replaces."""
    if decision.get('draft'):
        return [('Review', f'Not yet {verb} by a reviewer'), ('Drafted on', outcome_pdf._when(decision.get('created_at')))]
    return [('Approved by', decision.get(f'{verb}_by')), ('Approved on', outcome_pdf._when(decision.get(f'{verb}_at')))]


def _evidence(found: dict) -> list[tuple]:
    return [(f.get('id'), f.get('source'), str(f.get('text') or '')[:400]) for f in found.get('evidence') or []] or \
           [('-', 'None recorded', '')]


def rca_report(number: str, found: dict, confirmation: dict) -> tuple[str, bytes]:
    """Investigation outcome: problem, causes, confirmed root cause, evidence. Returns (file name, PDF bytes)."""
    analysis, record = found.get('analysis') or {}, found.get('record') or {}
    fingerprint = str(found.get('analysis_digest') or _fingerprint(analysis))
    label = record_label(record)
    content = [
        ('section', '1  Purpose and scope'),
        ('para', f"Investigation outcome of Windchill {label.lower() if label != 'CAPA' else label} {number} drafted by the EIF root cause analysis agent from the "
                 f"cited Windchill and EIF evidence below{', for review: no reviewer has confirmed it yet' if confirmation.get('draft') else ', and confirmed by a reviewer'}."),
        ('section', f'2  {label} identification'),
        ('rows', [(label, number), ('Title', record.get('title')), ('State', record.get('state')),
                  ('Analysis created', outcome_pdf._when(found.get('created_at')))]),
        ('section', '3  Investigation summary'),
        ('rows', [('Problem statement', (analysis.get('problem_statement') or {}).get('text'))]),
        ('table', ('Cause', 'Category', 'Status', 'Statement'),
         [(c.get('id'), c.get('category'), c.get('status'), c.get('statement')) for c in analysis.get('causes') or []]
         or [('-', '', '', 'None')], (0.08, 0.14, 0.12, 0.66)),
        ('section', '4  Root cause'),
        ('rows', [('Occurrence cause', confirmation.get('occurrence_cause')), ('Escape point', confirmation.get('escape_point')),
                  *_review(confirmation, 'confirmed')]),
        ('section', '5  Evidence'),
        ('table', ('Id', 'Source', 'Evidence'), _evidence(found), (0.08, 0.22, 0.70)),
        ('section', '6  Gaps and record integrity'),
        ('rows', [('Gaps', _gaps(analysis.get('gaps') or found.get('gaps') or [])),
                  ('Analysis fingerprint', found.get('analysis_digest')), ('Evidence fingerprint', found.get('evidence_digest'))]),
    ]
    meta = _meta('Investigation Outcome Report', 'RCA', record, number, 'EIF root cause analysis agent',
                 str(confirmation.get('confirmed_by') or ''), fingerprint)
    return f'EIF-RCA-{number}-{fingerprint[:8]}{"" if confirmation.get("draft") else "-confirmed"}.pdf', outcome_pdf.render_record(meta, content)


def solution_report(number: str, found: dict, selection: dict) -> tuple[str, bytes]:
    """Solution options and recommendation, with the parts and assemblies each option touches."""
    solution, record = found.get('solution') or {}, found.get('record') or {}
    rec = solution.get('recommendation') or {}
    fingerprint = str(found.get('solution_digest') or _fingerprint(solution))
    options = [(o.get('id'), o.get('action_type'), f"{o.get('title')}: {o.get('description') or ''}",
                ', '.join(o.get('addresses') or []), ', '.join(o.get('parts') or []) or '-') for o in solution.get('options') or []]
    where_used = (found.get('bom') or {}).get('where_used') or {}
    content = [
        ('section', '1  Purpose and scope'),
        ('para', f"Solution options for Windchill CAPA {number}, built by the EIF solution recommendation agent on the "
                 'root cause analysis and the product structure (BOM where-used)'
                 f"{', for review: no reviewer has selected an option yet' if selection.get('draft') else ', and selected by a reviewer'}."),
        ('section', '2  CAPA identification'),
        ('rows', [('CAPA', number), ('Title', record.get('title')), ('State', record.get('state')),
                  ('Options created', outcome_pdf._when(found.get('created_at')))]),
        ('section', '3  Solution options'),
        ('table', ('Option', 'Type', 'Option and description', 'Causes', 'Parts'), options or [('-', '', 'None', '', '')],
         (0.07, 0.15, 0.50, 0.10, 0.18)),
        ('section', '4  Recommendation'),
        ('rows', [('Recommended', ', '.join(rec.get('options') or [])), ('Rationale', rec.get('rationale')),
                  ('Proposed' if selection.get('draft') else 'Selected', ', '.join(selection.get('options') or [])),
                  *_review(selection, 'selected')]),
        ('section', '5  Product structure (where-used)'),
        ('rows', [(part, ' | '.join(' > '.join(map(str, c)) if isinstance(c, (list, tuple)) else str(c) for c in chains) or 'Top level')
                  for part, chains in where_used.items()] or [('Parts', None)]),
        ('section', '6  Evidence and record integrity'),
        ('table', ('Id', 'Source', 'Evidence'), _evidence(found), (0.08, 0.22, 0.70)),
        ('rows', [('Solution fingerprint', found.get('solution_digest'))]),
    ]
    meta = _meta('Solution Options Report', 'SOL', record, number, 'EIF solution recommendation agent',
                 str(selection.get('selected_by') or ''), fingerprint)
    return f'EIF-SOL-{number}-{fingerprint[:8]}{"" if selection.get("draft") else "-selected"}.pdf', outcome_pdf.render_record(meta, content)
