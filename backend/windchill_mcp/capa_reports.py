"""PDF reports attached to a Windchill CAPA: the investigation outcome (RCA agent) and the solution options
(solution recommendation agent). Same quality-record layout as the change outcome (outcome_pdf)."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from . import outcome_pdf


def _fingerprint(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def _meta(title: str, kind: str, record: dict, number: str, prepared_by: str, approved_by: str, fingerprint: str) -> dict[str, str]:
    return {'title': title, 'record_number': f'EIF-{kind}-{number}-{fingerprint[:8]}', 'prepared_by': prepared_by,
            'approved_in': 'EIF agentic orchestration',
            'note': f'Advisory record - uncontrolled when printed. Approved by {approved_by}; the EIF record is the record of truth.', 'reference': f'Windchill CAPA {number}',
            'eif_reference': str(record.get('title') or '')[:60], 'fingerprint': fingerprint}


def _evidence(found: dict) -> list[tuple]:
    return [(f.get('id'), f.get('source'), str(f.get('text') or '')[:400]) for f in found.get('evidence') or []] or \
           [('-', 'None recorded', '')]


def rca_report(number: str, found: dict, confirmation: dict) -> tuple[str, bytes]:
    """Investigation outcome: problem, causes, confirmed root cause, evidence. Returns (file name, PDF bytes)."""
    analysis, record = found.get('analysis') or {}, found.get('record') or {}
    fingerprint = str(found.get('analysis_digest') or _fingerprint(analysis))
    content = [
        ('section', '1  Purpose and scope'),
        ('para', f"Investigation outcome of Windchill CAPA {number} drafted by the EIF root cause analysis agent from the "
                 'cited Windchill and EIF evidence below, and approved in agentic orchestration.'),
        ('section', '2  CAPA identification'),
        ('rows', [('CAPA', number), ('Title', record.get('title')), ('State', record.get('state')),
                  ('Analysis created', outcome_pdf._when(found.get('created_at')))]),
        ('section', '3  Investigation summary'),
        ('rows', [('Problem statement', (analysis.get('problem_statement') or {}).get('text'))]),
        ('table', ('Cause', 'Category', 'Status', 'Statement'),
         [(c.get('id'), c.get('category'), c.get('status'), c.get('statement')) for c in analysis.get('causes') or []]
         or [('-', '', '', 'None')], (0.08, 0.14, 0.12, 0.66)),
        ('section', '4  Root cause'),
        ('rows', [('Occurrence cause', confirmation.get('occurrence_cause')), ('Escape point', confirmation.get('escape_point')),
                  ('Approved by', confirmation.get('confirmed_by')), ('Approved on', outcome_pdf._when(confirmation.get('confirmed_at')))]),
        ('section', '5  Evidence'),
        ('table', ('Id', 'Source', 'Evidence'), _evidence(found), (0.08, 0.22, 0.70)),
        ('section', '6  Gaps and record integrity'),
        ('rows', [('Gaps', '; '.join(map(str, analysis.get('gaps') or found.get('gaps') or [])) or None),
                  ('Analysis fingerprint', found.get('analysis_digest')), ('Evidence fingerprint', found.get('evidence_digest'))]),
    ]
    meta = _meta('Investigation Outcome Report', 'RCA', record, number, 'EIF root cause analysis agent',
                 str(confirmation.get('confirmed_by') or ''), fingerprint)
    return f'EIF-RCA-{number}-{fingerprint[:8]}.pdf', outcome_pdf.render_record(meta, content)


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
                 'approved root causes and the product structure (BOM where-used), and approved in agentic orchestration.'),
        ('section', '2  CAPA identification'),
        ('rows', [('CAPA', number), ('Title', record.get('title')), ('State', record.get('state')),
                  ('Options created', outcome_pdf._when(found.get('created_at')))]),
        ('section', '3  Solution options'),
        ('table', ('Option', 'Type', 'Option and description', 'Causes', 'Parts'), options or [('-', '', 'None', '', '')],
         (0.07, 0.15, 0.50, 0.10, 0.18)),
        ('section', '4  Recommendation'),
        ('rows', [('Recommended', ', '.join(rec.get('options') or [])), ('Rationale', rec.get('rationale')),
                  ('Selected', ', '.join(selection.get('options') or [])), ('Approved by', selection.get('selected_by')),
                  ('Approved on', outcome_pdf._when(selection.get('selected_at')))]),
        ('section', '5  Product structure (where-used)'),
        ('rows', [(part, ' | '.join(' > '.join(map(str, c)) if isinstance(c, (list, tuple)) else str(c) for c in chains) or 'Top level')
                  for part, chains in where_used.items()] or [('Parts', None)]),
        ('section', '6  Evidence and record integrity'),
        ('table', ('Id', 'Source', 'Evidence'), _evidence(found), (0.08, 0.22, 0.70)),
        ('rows', [('Solution fingerprint', found.get('solution_digest'))]),
    ]
    meta = _meta('Solution Options Report', 'SOL', record, number, 'EIF solution recommendation agent',
                 str(selection.get('selected_by') or ''), fingerprint)
    return f'EIF-SOL-{number}-{fingerprint[:8]}.pdf', outcome_pdf.render_record(meta, content)
