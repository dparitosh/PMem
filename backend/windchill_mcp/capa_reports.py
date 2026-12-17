"""PDF reports attached to a Windchill CAPA: the investigation outcome (RCA agent) and the solution options
(solution recommendation agent). Same quality-record layout as the change outcome (outcome_pdf)."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from . import outcome_pdf, report_words as words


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


def _meta(title: str, kind: str, record: dict, number: str, prepared_by: str, approved_by: str, fingerprint: str) -> dict[str, str]:
    return {'title': title, 'record_number': f'EIF-{kind}-{number}-{fingerprint[:8]}', 'prepared_by': prepared_by,
            'approved_in': 'EIF, by a reviewer' if approved_by else 'Not approved (draft)',
            'note': f"Advisory record, uncontrolled when printed. {f'Reviewed by {approved_by}' if approved_by else 'EIF draft, not yet reviewed by a person'}.", 'reference': f'Windchill {record_label(record)} {number}',
            'eif_reference': str(record.get('title') or '')[:60], 'fingerprint': fingerprint}


def _review(decision: dict, verb: str) -> tuple[str, str]:
    """The reviewer and date, or plainly that there is none. A reviewed report has its own file name, so it is attached
    next to the draft it replaces."""
    if decision.get('draft'):
        owner = f" Assigned reviewer: {decision['owner']} (Windchill owner)." if decision.get('owner') else ''
        return 'Review', f"No person has {verb} this yet. EIF drafted it on {words.day(decision.get('created_at'))}.{owner}"
    return 'Review', f"{verb.capitalize()} by {decision.get(f'{verb}_by')} on {words.day(decision.get(f'{verb}_at'))}."


def _record_rows(number: str, record: dict, evidence: list[dict]) -> list[tuple]:
    affected = [words.fact(f).removeprefix('Part affected: ').rstrip('.') for f in evidence if f.get('kind') == 'affected']
    return [(record_label(record), f"{number} - {record.get('title') or 'no title'}"), ('Status when analysed', record.get('state')),
            ('Parts affected', '; '.join(affected) or words.joined(record.get('parts') or []) or 'The record names no part.')]


def _facts(evidence: list[dict]) -> list[tuple]:
    """The evidence as statements, grouped by what it is about; Ref. is the number the causes cite."""
    return [('table', ('Ref.', title, 'Record'), rows, (0.08, 0.74, 0.18)) for title, rows in words.facts_by_group(evidence)] or \
        [('para', 'No facts were found in the records.')]


def _missing(items: list) -> list[tuple]:
    found = words.gaps(items)
    return [('table', ('#', 'Missing information'), [(str(i + 1), g) for i, g in enumerate(found)], (0.06, 0.94))] if found else \
        [('para', 'The analysis named no missing information.')]


def _stated(value: Any, cause: dict) -> str:
    """The cause text of a confirmation: 'C1', 'C1: text' or the reviewer's own words."""
    text = str(value or '').strip()
    if text.rstrip('.').lower() in ('not shown by the evidence', 'not confirmed'):
        return ''
    return str(cause.get('statement') or '') if text and text == cause.get('id') else re.sub(r'^C\d+: ', '', text)


def _causes(causes: list[dict], left: list[str], evidence: list[dict], confirmed: dict) -> list[tuple]:
    rows = [(f"{c.get('id')} {words.plain(c.get('statement'))}", words.AREA.get(str(c.get('category')), str(c.get('category') or '').capitalize()),
             words.STANDING['confirmed'] if confirmed and c is confirmed else words.standing(c.get('status')),
             words.support(c, evidence) or 'None cited') for c in causes]
    out: list[tuple] = [('table', ('Cause', 'Area', 'Standing', 'Records that point to it'), rows, (0.40, 0.14, 0.20, 0.26))] if rows else \
        [('para', 'No cause is recorded.')]
    if left:
        one = len(left) == 1
        out.append(('para', f"{words.joined(left)} of the EIF draft {'is' if one else 'are'} not listed: {'it only repeats' if one else 'they only repeat'} "
                            'the product structure or a planned change, which is not a cause.'))
    checks = [(c.get('id'), words.sentence(c.get('check'))) for c in causes if words.sentence(c.get('check'))]
    return out + ([('table', ('Cause', 'Check that would confirm it or rule it out'), checks, (0.10, 0.90))] if checks else [])


def rca_report(number: str, found: dict, confirmation: dict) -> tuple[str, bytes]:
    """Investigation outcome: conclusion, causes, what is missing, facts. Returns (file name, PDF bytes)."""
    analysis, record, evidence = found.get('analysis') or {}, found.get('record') or {}, found.get('evidence') or []
    fingerprint = str(found.get('analysis_digest') or _fingerprint(analysis))
    draft = bool(confirmation.get('draft'))
    causes, left = words.real_causes(analysis, evidence)
    by_id = {c.get('id'): c for c in analysis.get('causes') or []}
    main, missed = by_id.get(analysis.get('occurrence_cause')) or {}, by_id.get(analysis.get('escape_point')) or {}
    cause = words.plain(_stated(confirmation.get('occurrence_cause'), main))
    escape = words.plain(_stated(confirmation.get('escape_point'), missed))
    lead = 'The records do not show a cause yet.' if not cause else f'Confirmed cause: {cause}' if not draft else \
        f'Probable cause: {cause} No test or reviewer has confirmed it.'
    problem = next((words.fact(f) for f in evidence if str(f.get('text')).startswith('Description: ')), '') or \
        words.plain((analysis.get('problem_statement') or {}).get('text'))
    content = [
        ('section', '1  Conclusion'),
        ('lead', lead),
        ('rows', [('Problem', problem), *([('The cause rests on', words.support(main, evidence) or 'No record is cited.')] if main else []),
                  ('Why it was not caught', escape or words.NOT_CAUGHT_UNKNOWN), _review(confirmation, 'confirmed')]),
        ('section', f'2  The {record_label(record)} and the parts it affects'),
        ('rows', _record_rows(number, record, evidence)),
        ('section', '3  Causes considered'),
        *_causes(causes, left, evidence, {} if draft else main),
        ('section', '4  What is still missing'),
        *_missing(analysis.get('gaps') or found.get('gaps') or []),
        ('section', '5  Facts from the records'),
        *_facts(evidence),
        ('section', '6  References for traceability'),
        ('rows', [('Analysis fingerprint', found.get('analysis_digest')), ('Evidence fingerprint', found.get('evidence_digest'))]),
    ]
    meta = _meta('Investigation Outcome Report', 'RCA', record, number, 'EIF root cause analysis agent',
                 str(confirmation.get('confirmed_by') or ''), fingerprint)
    return f'EIF-RCA-{number}-{fingerprint[:8]}{"" if draft else "-confirmed"}.pdf', outcome_pdf.render_record(meta, content)


def _options(options: list[dict], chosen: list[str], draft: bool, no_cause: list[str]) -> list[tuple]:
    from .linked_quality import TYPE_PREFIX
    if not options:
        return [('para', 'No option is recorded.')]

    def mark(o: dict) -> str:
        return '' if str(o.get('id')) not in chosen else ' (Proposed)' if draft else ' (Selected)'
    unproven = [str(o.get('id')) for o in options if not words.proof(o.get('verification'))]
    many = len(unproven) > 1
    baseless = [str(o.get('id')) for o in options if o.get('addresses') and set(o['addresses']) <= set(no_cause)]
    return [
        ('table', ('Option', 'What is done', 'Parts', 'How its effect is shown'),
         [(f"{o.get('id')}{mark(o)} {words.plain(TYPE_PREFIX.sub('', str(o.get('title') or '')))}", words.plain(o.get('description')) or words.NOT_STATED,
           ', '.join(o.get('parts') or []) or 'None named', words.proof(o.get('verification')) or words.NOT_STATED) for o in options], (0.28, 0.32, 0.16, 0.24)),
        ('table', ('Option', 'Purpose', 'Cause', 'Risk', 'Effort'),
         [(o.get('id'), words.ACTION_TYPE.get(str(o.get('action_type')), str(o.get('action_type') or words.NOT_STATED)),
           ', '.join(o.get('addresses') or []) or words.NOT_STATED, str(o.get('risk') or words.NOT_STATED).capitalize(),
           str(o.get('effort') or words.NOT_STATED).capitalize()) for o in options], (0.10, 0.46, 0.16, 0.14, 0.14)),
        ('para', 'Risk and effort are estimates by the EIF agent, not measured values.'),
        *([('para', f"Option{'s' if many else ''} {words.joined(unproven)} {'do' if many else 'does'} not say how the effect is shown. "
                    f"Add this before selecting {'them' if many else 'it'}.")] if unproven else []),
        *([('para', f"Option{'s' if len(baseless) > 1 else ''} {words.joined(baseless)} {'name' if len(baseless) > 1 else 'names'} {words.joined(no_cause)} as the cause, "
                    'but that entry only repeats the product structure or a planned change. State the cause before selecting.')] if baseless else [])]


def solution_report(number: str, found: dict, selection: dict) -> tuple[str, bytes]:
    """Solution options: what is proposed or selected, what each option does, how its effect is shown, and the products it touches."""
    solution, record, evidence = found.get('solution') or {}, found.get('record') or {}, found.get('evidence') or []
    rec, rca, draft = solution.get('recommendation') or {}, found.get('rca') or {}, bool(selection.get('draft'))
    fingerprint = str(found.get('solution_digest') or _fingerprint(solution))
    options = solution.get('options') or []
    chosen = [str(o) for o in selection.get('options') or rec.get('options') or []]
    main = next((c for c in rca.get('causes') or [] if c.get('id') == rca.get('occurrence_cause')), {})
    chains = (found.get('bom') or {}).get('where_used') or {}
    named = f"option{'s' if len(chosen) > 1 else ''} {words.joined(chosen)}"
    lead = 'No option is recommended yet.' if not chosen else f'EIF proposes {named}. No reviewer has selected an option yet.' if draft else \
        f"{selection.get('selected_by')} selected {named}."
    standing = 'Confirmed by a reviewer' if rca.get('confirmed') else words.standing(main.get('status'))
    tops = words.top_assemblies(chains)
    content = [
        ('section', '1  Conclusion'),
        ('lead', lead),
        ('rows', [('Reason given', words.sentence(rec.get('rationale'))),
                  ('Cause addressed', f"{words.plain(main.get('statement'))} {standing}." if main else 'No cause is established yet.'),
                  ('Before release', 'Record a result that shows the effect of each chosen option.'), _review(selection, 'selected')]),
        ('section', '2  The CAPA and the parts it affects'),
        ('rows', [*_record_rows(number, record, evidence),
                  ('Where these parts are used', ' '.join(words.where_used(chains)) or 'No higher assembly is recorded.'),
                  *([('Products affected', words.joined(tops))] if tops else [])]),
        ('section', '3  Options'),
        *_options(options, chosen, draft, words.real_causes(rca, evidence)[1]),
        ('section', '4  What is still missing'),
        *_missing(solution.get('gaps') or found.get('gaps') or []),
        ('section', '5  Facts from the records'),
        *_facts(evidence),
        ('section', '6  References for traceability'),
        ('rows', [('Solution fingerprint', found.get('solution_digest'))]),
    ]
    meta = _meta('Solution Options Report', 'SOL', record, number, 'EIF solution recommendation agent',
                 str(selection.get('selected_by') or ''), fingerprint)
    return f'EIF-SOL-{number}-{fingerprint[:8]}{"" if draft else "-selected"}.pdf', outcome_pdf.render_record(meta, content)
