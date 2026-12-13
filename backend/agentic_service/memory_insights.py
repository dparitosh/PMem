"""What EIF has learned from quality records: causes, proposed actions and approved lessons, read from retained agent results.

Read-only and deterministic: counts come from stored records, nothing is inferred and no model is called.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

CAUSE_STATUSES = ('supported', 'possible', 'ruled out')


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [item for item in value or [] if isinstance(item, dict)]


def _causes(analysis: dict[str, Any]) -> list[dict[str, Any]]:
    """Causes the evidence supports come first, then possible ones, then those ruled out."""
    rank = {status: index for index, status in enumerate(CAUSE_STATUSES)}
    rows = [{'id': item.get('id'), 'statement': item.get('statement') or '', 'category': item.get('category') or 'not recorded',
             'status': item.get('status') or 'not recorded', 'check': item.get('check') or '',
             'evidence_count': len(item.get('evidence_for') or [])} for item in _dicts(analysis.get('causes'))]
    return sorted(rows, key=lambda row: rank.get(row['status'], len(rank)))


def _actions(stored: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not stored or not stored.get('accepted'):
        return []
    solution = stored.get('solution') or {}
    recommended = set((solution.get('recommendation') or {}).get('options') or [])
    return [{'title': item.get('title') or '', 'type': item.get('action_type') or 'not recorded', 'parts': list(item.get('parts') or []),
             'verification': item.get('verification') or '', 'recommended': item.get('id') in recommended} for item in _dicts(solution.get('options'))]


def build(analyses: dict[str, Any], solutions: dict[str, Any], reports: dict[str, Any], lessons: dict[str, Any]) -> dict[str, Any]:
    """One row per quality record, plus the patterns across records."""
    kept: dict[tuple[str, str], dict[str, Any]] = {}
    for part, entry in lessons.items():
        for item in _dicts((entry or {}).get('items')):
            row = kept.setdefault((item.get('source') or '', item.get('lesson') or ''), {
                'source': item.get('source') or '', 'lesson': item.get('lesson') or '', 'approved_by': item.get('approved_by') or '',
                'approved_at': item.get('approved_at') or '', 'parts': []})
            row['parts'].append(part)
    records, by_category, by_part = [], defaultdict(Counter), defaultdict(list)
    for key in sorted({*analyses, *reports, *(f'CAPA:{number}' for number in solutions)}):
        kind, _, number = key.partition(':')
        found, solved, report = analyses.get(key) or {}, solutions.get(number) if kind == 'CAPA' else None, reports.get(key) or {}
        source = found.get('record') or (solved or {}).get('record') or report.get('record') or {}
        analysis = (found.get('analysis') or {}) if found.get('accepted') else {}
        causes, confirmation = _causes(analysis), found.get('confirmation') or {}
        parts = sorted(source.get('parts') or [])
        label = f'{kind} {number}'
        for cause in causes:
            by_category[cause['category']][cause['status']] += 1
        for part in parts:
            by_part[part].append(label)
        records.append({
            'kind': kind, 'number': number, 'title': source.get('title') or '', 'state': source.get('state') or '', 'parts': parts,
            'lots': list(source.get('lots') or []), 'problem': (analysis.get('problem_statement') or {}).get('text') or '',
            'causes': causes, 'occurrence_cause': analysis.get('occurrence_cause') or '', 'cause_confirmed': bool(confirmation.get('occurrence_cause')),
            'actions': _actions(solved), 'missing_evidence': list(analysis.get('gaps') or []),
            'solution_rejected': bool(solved) and not solved.get('accepted'),
            'report': 'approved' if report.get('approval') else 'awaiting approval' if report.get('accepted') else 'not accepted' if report else 'none',
            'lessons': [row for (origin, _), row in kept.items() if origin == label],
            'updated_at': max((item.get('created_at') or '' for item in (found, solved or {}, report)), default='')})
    records.sort(key=lambda row: row['updated_at'], reverse=True)
    categories = [{'category': name, 'total': sum(counts.values()), **{status.replace(' ', '_'): counts[status] for status in CAUSE_STATUSES}}
                  for name, counts in by_category.items()]
    return {
        'records': records,
        'totals': {'records': len(records), 'causes': sum(len(row['causes']) for row in records),
                   'supported_causes': sum(cause['status'] == 'supported' for row in records for cause in row['causes']),
                   'confirmed_causes': sum(row['cause_confirmed'] for row in records),
                   'actions': sum(len(row['actions']) for row in records), 'approved_lessons': len(kept),
                   'reports_awaiting_approval': sum(row['report'] == 'awaiting approval' for row in records)},
        'cause_categories': sorted(categories, key=lambda row: (-row['total'], row['category'])),
        'recurring_parts': [{'part': part, 'records': sorted(names)} for part, names in
                            sorted(by_part.items(), key=lambda item: (-len(item[1]), item[0])) if len(names) > 1],
        'lessons': sorted(kept.values(), key=lambda row: row['approved_at'], reverse=True)}


def read() -> dict[str, Any]:
    from backend.mesh_store import PostgresRegistry  # noqa: PLC0415
    return build(*(PostgresRegistry(name).all() for name in
                   ('windchill_rca_analyses', 'windchill_capa_solutions', 'windchill_summary_reports', 'windchill_lessons')))
