"""What Windchill already knows about a change: the CAPAs linked to it, and earlier changes and CAPAs on the same parts.

Read only. A linked CAPA gives its root cause and selected options to the change record, named as coming from that CAPA.
It never changes the disposition: a recommendation is not a test result, so the record says what is still missing."""
from __future__ import annotations

import re
from typing import Any, Awaitable, Callable

from . import contract, report_words
from .rca_evidence import RowReader, _v, affected, list_query

Stored = Callable[[str], Awaitable[dict[str, Any] | None]]   # 'rca/CAPA/<n>' or 'solution/CAPA/<n>' from EIF
CAPA_ID = 'com.ptc.qualitymanagement.capa'
MAX_CAPAS, MAX_HISTORY = 3, 12
TYPE_PREFIX = re.compile(r'(?i)^(?:containment|correction|corrective(?: action)?|prevention|preventive(?: action)?)\s*:\s*')   # shown in its own place
NO_DECISION = 'No EIF decision recorded'
EIF_TEXT = {'CR': (('EIF_IMPACT_SUMMARY', ('Disposition:',)),),
            'CAPA': (('EIF_RECOMM_OPTION', ('Selected:', 'Proposed by the EIF agent')),
                     ('EIF_RCA', ('Occurrence cause:', 'Drafted by the EIF agent', 'Confirmed by')))}
CAUSE_WORDS = {'confirmed': 'confirmed', 'supported': 'supported by evidence, to be confirmed by testing', 'possible': 'possible, not confirmed'}


def _short(text: Any, limit: int = 300) -> str:
    text = _v(text)
    return text if len(text) <= limit else text[:limit].rsplit(' ', 1)[0] + ' ...'


async def _capa(number: str, title: str, stored: Stored) -> dict[str, Any]:
    rca, solution = await stored(f'rca/CAPA/{number}'), await stored(f'solution/CAPA/{number}')
    out: dict[str, Any] = {'number': number, 'title': title, 'cause': None, 'cause_status': None, 'escape_point': None, 'options': [],
                           'rationale': None, 'reviewed_by': None, 'selected_by': None,
                           'problem': None, 'lots': [], 'support': None, 'where_used': {}}
    if rca and rca.get('accepted'):
        analysis, confirmation = rca.get('analysis') or {}, rca.get('confirmation') or {}
        causes = {c.get('id'): c for c in analysis.get('causes') or [] if isinstance(c, dict)}
        cause = causes.get(analysis.get('occurrence_cause')) or {}
        facts = rca.get('evidence') or []
        described = next((str(f.get('text')) for f in facts if str(f.get('text')).startswith('Description: ')), '')
        cited = [report_words.record_name(f) for f in facts if f.get('id') in (cause.get('evidence_for') or [])]
        out.update(problem=_short(described.removeprefix('Description: ')) or None, lots=(rca.get('record') or {}).get('lots') or [],
                   support=report_words.joined(cited) or None)
        escape = causes.get(analysis.get('escape_point')) or {}
        out.update(cause=_short(confirmation.get('occurrence_cause') or cause.get('statement')) or None,
                   cause_status='confirmed' if confirmation else cause.get('status'), reviewed_by=confirmation.get('confirmed_by'),
                   escape_point=_short(confirmation.get('escape_point') or escape.get('statement')) or None)
    if solution and solution.get('accepted'):
        plan, selection = solution.get('solution') or {}, solution.get('selection') or {}
        recommendation = plan.get('recommendation') or {}
        out['where_used'] = (solution.get('bom') or {}).get('where_used') or {}
        chosen = selection.get('options') or recommendation.get('options') or []
        out['options'] = [{'id': o.get('id'), 'type': o.get('action_type'), 'title': TYPE_PREFIX.sub('', _short(o.get('title'), 200)), 'parts': o.get('parts') or [],
                           'verification': re.sub(r'(?i)^required:\s*', '', _short(o.get('verification')))} for o in plan.get('options') or [] if o.get('id') in chosen]
        out.update(rationale=_short(recommendation.get('rationale')) or None, selected_by=selection.get('selected_by'))
    return out


def _decision(row: dict, kind: str) -> str:
    """The decision EIF wrote on the record; text a person or a test put there is not quoted as EIF's."""
    if _v(row.get('EIF_SOURCE_ID')).startswith('EIF-'):
        for field, start in EIF_TEXT[kind]:   # EIF's own texts begin this way
            raw = str(row.get(field) or '').strip()
            if raw.startswith(start):
                return _short(' '.join(raw.splitlines()[:2]).replace('needs_evidence', 'needs evidence').replace('review_required', 'review required'), 260)
    return NO_DECISION


async def collect(number: str, read_rows: RowReader, stored: Stored) -> dict[str, Any]:
    """{capas, history} for one change. Raises when Windchill or EIF cannot be read, so a gap is never shown as 'none'."""
    tool, args = contract.change_with_references(number)
    rows = await read_rows(tool, args)
    if not rows:
        return {'capas': [], 'history': []}
    row = rows[0]
    parts, title = {i['number'] for i in affected(row)}, _v(row.get('Name')).casefold()
    change = {'title': _v(row.get('Name')), 'state': _v(row.get('State')), 'description': _short(row.get('Description')) or None,
              'parts': [{'number': i['number'], 'name': i['name']} for i in affected(row)]}
    if _v(row.get('CreatedBy')):
        change['owner'] = _v(row.get('CreatedBy'))[:128]  # the change's Windchill owner: its assigned reviewer
    linked = {_v(o.get('Number')): _v(o.get('Name')) for o in row.get('ReferenceObjects') or []
              if isinstance(o, dict) and CAPA_ID in str(o.get('ID')) and contract.NUMBER.match(_v(o.get('Number')))}
    capas = [await _capa(n, name, stored) for n, name in sorted(linked.items())[:MAX_CAPAS]]
    history = []
    sources = (('CR', {'domain': 'ChangeMgmt', 'entity_set': 'ChangeRequests', 'expand': 'AffectedObjects', 'orderby': 'LastModified desc', 'top': 200}),
               ('CAPA', list_query('CAPA', 200)))
    for kind, query in sources:
        for other in await read_rows(contract.TOOL_QUERY, query):
            n = _v(other.get('Number'))
            shared = sorted(parts & {i['number'] for i in affected(other)})
            if not shared or n in linked or (kind == 'CR' and n == number):
                continue
            if kind == 'CAPA':
                from .attribute_sync import with_current_review
                other = await with_current_review(other, n, stored)
            history.append({'kind': kind, 'number': n, 'title': _short(other.get('Name'), 160), 'state': _v(other.get('State')), 'parts': shared,
                            'decision': _decision(other, kind), 'same_title': kind == 'CR' and _v(other.get('Name')).casefold() == title,
                            'created': _v(other.get('CreatedOn'))[:10]})
    history.sort(key=lambda h: (h['decision'] == NO_DECISION, not h['same_title'], -len(h['parts']), h['number']))
    return {'change': change, 'capas': capas, 'history': history[:MAX_HISTORY], 'history_total': len(history)}


def _missing(capa: dict[str, Any]) -> list[str]:
    missing = []
    if not capa['cause']:
        missing.append('an accepted root cause')
    elif capa['cause_status'] != 'confirmed':
        missing.append('a test that confirms the occurrence cause')
    if not capa['escape_point']:
        missing.append('the escape point (why the defect was not caught)')
    if capa['options']:
        missing.append(f"verification results for {', '.join(o['id'] for o in capa['options'])}")
    else:
        missing.append('a selected solution option')
    return missing


def apply(document: dict[str, Any], found: dict[str, Any]) -> dict[str, Any]:
    """The outcome document with the linked records. When the decision found nothing to check, its reason now says what
    the linked CAPA holds and what is missing. The disposition and any decision based on a checked case stay."""
    document = {**document, 'linked_quality': found}
    decision = document.get('decision') or {}
    if not found.get('capas') or decision.get('disposition') != 'needs_evidence' or document.get('findings') or document.get('options'):
        return document
    capa = next((c for c in found['capas'] if c['cause'] and c['options']), found['capas'][0])
    name = f"CAPA {capa['number']}"
    cause = f"Cause: {capa['cause'].rstrip('.')} ({CAUSE_WORDS.get(capa['cause_status'], 'status not recorded')})." if capa['cause'] else 'It has no accepted root cause yet.'
    escape = f"Escape point: {capa['escape_point'].rstrip('.')}." if capa['escape_point'] else 'Escape point: not shown.'
    options = '; '.join(f"{o['id']} {o['title']}" for o in capa['options'])
    missing = _missing(capa)
    document['decision'] = {**decision, 'checked_reason': decision.get('rationale'),
                            'rationale': f'{name} is linked to this change. {cause} {escape}',
                            'recommendation': f'From {name}: {options}' if options else decision.get('recommendation'),
                            'next_action': f"Record in {name}: {'; '.join(missing)}."}
    return document


def summary_lines(document: dict[str, Any]) -> list[str]:
    """The Windchill summary field (500 characters): decision, linked CAPA, what is missing and how much history there is."""
    found, decision = document.get('linked_quality') or {}, document.get('decision') or {}
    eif = document.get('eif') or {}
    capa = next((c for c in found['capas'] if c['cause'] and c['options']), found['capas'][0])
    chosen = ', '.join(o['id'] for o in capa['options'])
    past = [h for h in found.get('history') or [] if h['decision'] != NO_DECISION]
    analysis = document.get('disposition_analysis') or {}
    checks = f" ({analysis['met']} of {analysis['total']} checks met, see report)" if analysis else ''
    return [f"Disposition: {str(decision.get('disposition')).replace('_', ' ')}{checks}",
            f"Linked CAPA {capa['number']}: {_short(capa['cause'] or 'no accepted root cause', 110).rstrip('.')}"
            + (f" ({capa['cause_status']})" if capa['cause_status'] else ''),
            *([f'Recommended options from the CAPA: {chosen}'] if chosen else []),
            'Missing: ' + '; '.join(re.sub(r' \(.*?\)', '', m) for m in _missing(capa)),
            f"Past records on these parts: {found.get('history_total', len(found.get('history') or []))}, {len(past)} with an EIF decision" + ('' if checks else ' (see report)'),
            f"EIF change request {eif.get('change_request_number')}, change order {eif.get('change_order_number')}."]
