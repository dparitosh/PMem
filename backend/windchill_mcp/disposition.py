"""How EIF reached the disposition of a change: the checks, each option, and the dispositions it could have given.

Built only from the outcome document, after the decision. It explains the decision and never changes it."""
from __future__ import annotations

from typing import Any

MET, PARTLY, NOT_MET = 'met', 'partly met', 'not met'
RULE = ('EIF gives "review required" when the linked engineering investigation has an option that meets every requirement, '
        'or when an authorized reviewer has verified the occurrence cause and escape point. Otherwise it gives "needs evidence".')


def _words(value: Any) -> str:
    return ' '.join(str(value or '').replace('_', ' ').split())


def _best(capas: list[dict]) -> dict:
    return next((c for c in capas if c.get('cause') and c.get('options')), capas[0] if capas else {})


def _options(document: dict[str, Any], capa: dict) -> list[dict[str, str]]:
    preferred = (document.get('decision') or {}).get('recommendation')
    preferred = preferred.get('preferred_option_iris') or [] if isinstance(preferred, dict) else []
    rows = []
    for o in document.get('options') or []:
        coverage = o.get('coverage')
        if coverage == 'requirements_not_met':
            result, why = 'Not suitable', 'Does not meet every requirement.'
        elif coverage in ('requirements_met', 'verified'):
            result = 'Preferred, for engineering review' if o.get('option') in preferred else 'Possible alternative'
            why = 'Meets every requirement.' if coverage == 'requirements_met' else 'Occurrence cause and escape point evidence verified.'
        else:
            result, why = 'Hold', 'Its evidence is incomplete or not verified.'
        rows.append({'option': _words(o.get('option')) if ' ' in str(o.get('option')) else str(o.get('option')), 'result': result, 'why': why})
    if rows:
        return rows
    for o in capa.get('options') or []:
        needed = f"Needs a recorded result: {o['verification'].rstrip('.')}." if o.get('verification') else 'No way to verify its effect is recorded.'
        contain = o.get('type') == 'containment'
        rows.append({'option': f"{o.get('id')} {o.get('title')}", 'result': 'Decide in the CAPA' if contain else 'Hold',
                     'why': ('The hold is for permanent correction, not containment. ' if contain else 'Permanent action, effect not shown yet. ') + needed})
    return rows


def analyse(document: dict[str, Any]) -> dict[str, Any] | None:
    """{disposition, rule, checks, options, alternatives}; None when there is no decision."""
    decision = document.get('decision') or {}
    disposition = decision.get('disposition')
    if not disposition:
        return None
    found = document.get('linked_quality') or {}
    capas, options, findings = found.get('capas') or [], document.get('options') or [], document.get('findings') or []
    capa = _best(capas)
    source = f"CAPA {capa.get('number')}" if capa else ''
    passing = [str(o.get('option')) for o in options if o.get('coverage') in ('requirements_met', 'verified')]
    verified = any(o.get('coverage') == 'verified' for o in options)
    reason = decision.get('checked_reason') or decision.get('rationale') or 'No reason was recorded.'
    checks: list[dict[str, str]] = []

    def check(name: str, result: str, basis: str, decides: bool = False) -> None:
        checks.append({'check': name, 'result': result, 'basis': basis, 'decides': decides})

    check('Engineering evidence checked for this change', MET if options or findings else NOT_MET,
          f'{len(options)} option(s) were checked in the linked investigation.' if options else
          f'{len(findings)} finding(s) were checked.' if findings else reason, True)
    check('An option meets every requirement', MET if passing else NOT_MET,
          ', '.join(passing) if passing else 'No option checked against the requirements meets all of them.' if options
          else 'No option has been checked against the requirements.', True)
    if verified:
        check('Occurrence cause and escape point', MET, 'Verified by the authorized review.', True)
    elif capa or not options:
        status = capa.get('cause_status')
        check('Occurrence cause', MET if status == 'confirmed' else PARTLY if capa.get('cause') else NOT_MET,
              f"{source}: {capa['cause'].rstrip('.')}." + ('' if status == 'confirmed' else ' Not confirmed by a test or a reviewer.')
              if capa.get('cause') else f'{source} has no accepted root cause.' if capa else 'No linked CAPA gives a cause.')
        check('Escape point (why it was not caught)', MET if capa.get('escape_point') else NOT_MET,
              f"{source}: {capa['escape_point']}" if capa.get('escape_point') else 'Not shown by the evidence.')
        if capa:
            chosen = [o['id'] for o in capa.get('options') or []]
            check('Corrective options selected', MET if chosen and capa.get('selected_by') else PARTLY if chosen else NOT_MET,
                  f"{', '.join(chosen)} in {source}" + (f", selected by {capa['selected_by']}." if capa.get('selected_by') else ', recommended by the agent and not selected by a reviewer.')
                  if chosen else f'{source} has no recommended option.')
    else:
        check('Occurrence cause and escape point', NOT_MET, 'The linked investigation checks requirements only; this evidence was not checked.')
    repeats = [h['number'] for h in found.get('history') or [] if h.get('same_title')]
    if repeats:
        check('Not a repeat of an earlier change', NOT_MET, f"Same title and shared parts: {', '.join(repeats)}. Check whether this change repeats them.")
    given = {'needs_evidence': 'needs evidence', 'review_required': 'review required'}
    unmet = [c['check'] for c in checks if c['decides'] and c['result'] != MET]
    alternatives = [{'disposition': label, 'given': key == disposition, 'why': (
        ('The deciding checks are not met: ' + '; '.join(unmet) + '.' if unmet else reason) if key == disposition == 'needs_evidence' else
        reason if key == disposition else
        'Not possible yet: no option is shown to meet every requirement and no authorized review is recorded.' if key == 'review_required' else
        'Not needed: the evidence is enough for an engineering review.')} for key, label in given.items()]
    return {'disposition': given.get(disposition, _words(disposition)), 'rule': RULE, 'checks': checks, 'options': _options(document, capa),
            'alternatives': alternatives, 'met': sum(c['result'] == MET for c in checks), 'total': len(checks)}
