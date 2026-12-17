"""Plain statements for the PDF reports, built only from what the records hold.

Nothing is inferred or generated here: a value that is not recorded is said to be not recorded, and a draft is never
called reviewed. Identifiers, field names and unfinished agent text are turned into words or left out."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

NOT_STATED = 'Not stated'
NOT_CAUGHT_UNKNOWN = 'Not known. The records name no inspection or test that should have found it.'
# A status clause inside a cause text; the report states the status itself, next to the cause.
STATUS_CLAUSE = re.compile(r'(?i)\s+(?:is|are)\s+a\s+supported\s+causal\s+hypothesis\b(?:\s*;\s*confirm by controlled testing)?')
STATE = re.compile(r'\s*\(state ([^()]*)\)')
JARGON = re.compile(r'\s*\((?:no related change names an EIF case|[a-z]+ not linked)\)')
# Template words an agent left unfilled.
UNFILLED = {'', '...', '…', '-', 'none', 'n/a', 'how the effect is measured', 'what is measured, how, and the limit it must meet', 'what to check'}
AREA = {'material': 'Material', 'method': 'Method', 'machine': 'Machine', 'people': 'People', 'measurement': 'Measurement',
        'environment': 'Environment', 'design': 'Design'}
STANDING = {'confirmed': 'Confirmed', 'supported': 'Probable: supported by the records, not proven by a test',
            'possible': 'Possible: not confirmed', 'ruled_out': 'Ruled out', 'excluded': 'Ruled out'}
ACTION_TYPE = {'containment': 'Containment (limits the problem now)', 'correction': 'Correction (repairs what is wrong)',
               'corrective': 'Corrective action (removes the cause)', 'preventive': 'Prevention (stops it coming back)'}
# Kinds of evidence that describe the product or a planned change; repeating one of them is not a cause.
NOT_A_CAUSE = {'structure', 'bom', 'part', 'process', 'affected', 'change'}
HIDDEN_FIELDS = {'FolderLocation', 'DefaultUnit', 'EIF_SOURCE_ID', 'EIF_STATUS', 'EIF_IMPACT_SUMMARY'}
FIELD_WORDS = {'Source': 'made or bought', 'CreatedOn': 'Created on', 'DateFileOpened': 'File opened on', 'OccurrenceDate': 'Occurred on',
               'SourceType': 'Raised from', 'SubjectType': 'Subject', 'ControlAuthority': 'Responsible', 'ReviewOutcome': 'Review outcome in Windchill',
               'PrimaryCode': 'Defect code', 'PrimaryCodePath': 'Defect code group', 'NonconformanceType': 'Type'}
GROUPS = (('The problem as recorded', {'problem', 'classification', 'when', 'affected'}),
          ('Measurements and tests', {'measurement'}),
          ('Related quality records and changes', {'related', 'change', 'plan', 'action', 'lesson', 'solution'}),
          ('Parts, structure and process', {'part', 'structure', 'bom', 'process'}))


def day(value: Any) -> str:
    """'2026-12-12T13:00:48Z' -> '12 Dec 2026'."""
    try:
        return datetime.strptime(str(value or '')[:10], '%Y-%m-%d').strftime('%d %b %Y').lstrip('0')
    except ValueError:
        return 'date not recorded'


def sentence(text: Any) -> str:
    """One statement: capital first letter, one full stop. Unfilled agent text gives ''."""
    text = ' '.join(str(text or '').split())
    if text.strip(' .').casefold() in {u.strip(' .') for u in UNFILLED}:
        return ''
    return text[0].upper() + text[1:].rstrip(' .;') + '.'


def plain(text: Any) -> str:
    """A cause or option text without the status words the report gives in their own place."""
    return sentence(STATE.sub('', STATUS_CLAUSE.sub('', JARGON.sub('', str(text or '')))))


def joined(items: list[str]) -> str:
    items = [str(i) for i in items if i]
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}" if items else ''


def standing(status: Any) -> str:
    return STANDING.get(str(status or '').strip().lower().replace(' ', '_'), 'Status not recorded')


def proof(text: Any) -> str:
    """How the effect of an option is shown, or that the option does not say."""
    return sentence(re.sub(r'(?i)^required:\s*', '', str(text or '')))


def real_causes(analysis: dict, evidence: list[dict]) -> tuple[list[dict], list[str]]:
    """The causes, and the ids of entries that are none: they only repeat a product or change record."""
    facts = {e.get('id'): e for e in evidence}
    kept, left = [], []
    for c in analysis.get('causes') or []:
        text = ' '.join(str(c.get('statement') or '').split()).rstrip('. ').casefold()
        cited = [facts[i] for i in c.get('evidence_for') or [] if i in facts] if 'evidence_for' in c else \
            [e for e in evidence if text and text in str(e.get('text')).casefold()]
        repeats = any(text and text in str(e.get('text')).casefold() for e in cited)
        if repeats and all(e.get('kind') in NOT_A_CAUSE for e in cited) and c.get('id') not in (analysis.get('occurrence_cause'), analysis.get('escape_point')):
            left.append(str(c.get('id')))
        else:
            kept.append(c)
    return kept, left


def support(cause: dict, evidence: list[dict]) -> str:
    """'Problem report 00001 (E9)': the records a cause rests on."""
    facts = {e.get('id'): e for e in evidence}
    return joined([f"{record_name(facts[i])} ({i})" for i in cause.get('evidence_for') or [] if i in facts])


def record_name(fact: dict) -> str:
    match = re.match(r'(Nonconformance|Problem report|CAPA plan|CAPA|Change|Part)\s+' + re.escape(str(fact.get('source') or '')) + r'\b', str(fact.get('text') or ''))
    return match.group(0) if match else str(fact.get('source') or 'record not named')


def _fields(text: str) -> str:
    """'State Released; EIF_BORE_DIAMETER 30.0; FolderLocation /x' -> 'State: Released. Bore diameter: 30.0 (unit not recorded).'"""
    out = []
    for item in text.split(';'):
        name, _, value = item.strip().partition(' ')
        if not value or name in HIDDEN_FIELDS:
            continue
        label = FIELD_WORDS.get(name) or re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', name.removeprefix('EIF_').replace('_', ' ')).lower()
        unit = ' (unit not recorded)' if name.startswith('EIF_') and re.fullmatch(r'-?\d+(?:\.\d+)?', value) else ''
        out.append(f'{label[0].upper()}{label[1:]}: {value}{unit}.')
    return ' '.join(out)


def fact(item: dict) -> str:
    """One evidence entry as a statement a reader without EIF knowledge understands."""
    kind, text = item.get('kind'), str(item.get('text') or '')
    if kind == 'classification' or kind == 'when':
        value = _fields(text)
        return re.sub(r'(\d{4}-\d\d-\d\d)', lambda m: day(m.group(1)), value) or sentence(text)
    if kind == 'part' and ': ' in text:
        name, _, rest = text.partition(': ')
        return f'{name}. {_fields(rest)}'.strip()
    if kind == 'action':
        match = re.match(r'Existing action (\S+) \((.*), state ([^)]*)\): (.*?)\.? ?Effectiveness measure: (.*)$', text)
        if match:
            number, label, state, what, measure = match.groups()
            return (f"Action {number}, {label.lower()}, status {state}. {sentence(what) or 'It has no description.'} "
                    f"{'Effectiveness measure: ' + sentence(measure) if sentence(measure) else 'No effectiveness measure is recorded.'}")
    text = re.sub(r'^(Description|AdditionalDetails|RequestAdditionalInformation|ReviewAdditionalInformation|ProblemDescription|Reason|Resolution): ', '', text)
    text = re.sub(r' \(top assembly [^)]*\)', '', text)
    text = re.sub(r'^Affected (?=\S+ )', 'Part affected: ', text)
    text = text.replace(' -> ', ', which is used in ')
    return sentence(STATE.sub(r' (status: \1)', text))


def facts_by_group(evidence: list[dict]) -> list[tuple[str, list[tuple]]]:
    known = set().union(*(kinds for _, kinds in GROUPS))
    out = []
    for i, (title, kinds) in enumerate(GROUPS):
        same: dict[tuple, list[str]] = {}   # two agents' readings of one record give one line with both references
        for e in evidence:
            if e.get('kind') in kinds or (i == 0 and e.get('kind') not in known):
                same.setdefault((fact(e), e.get('source')), []).append(str(e.get('id')))
        if same:
            out.append((title, [(', '.join(ids), text, source) for (text, source), ids in same.items()]))
    return out


def gaps(items: list) -> list[str]:
    """What is missing, each said once."""
    out: list[str] = []
    for g in items:
        text = plain(re.sub(r'(?i)^escape point not shown\b', 'It is not known why the defect was not caught', str(g or '')))
        if text and text not in out:
            out.append(text)
    return out


def where_used(chains: dict[str, list]) -> list[str]:
    """{'SHAFT': [['SHAFT', 'ROTOR', 'MOTOR']]} -> 'SHAFT is used in ROTOR, which is used in MOTOR.'"""
    out = []
    for part, paths in (chains or {}).items():
        for path in paths or []:
            names = [str(p) for p in path] if isinstance(path, (list, tuple)) else [str(path)]
            names = names[1:] if names and names[0] == part else names
            if names:
                out.append(f"{part} is used in {', which is used in '.join(names)}.")
    return list(dict.fromkeys(out))


def top_assemblies(chains: dict[str, list]) -> list[str]:
    return sorted({str(path[-1]) for paths in (chains or {}).values() for path in paths or [] if isinstance(path, (list, tuple)) and len(path) > 1})


def missing(capa: dict) -> str:
    """What the linked CAPA still has to show before the change can go to engineering review."""
    out = []
    if not capa.get('cause'):
        out.append('an accepted root cause')
    elif capa.get('cause_status') != 'confirmed':
        out.append('a test result that confirms the cause')
    if not capa.get('escape_point'):
        out.append('the reason why the defect was not caught')
    options = [o['id'] for o in capa.get('options') or []]
    out.append(f"a result that shows the effect of {'options' if len(options) > 1 else 'option'} {joined(options)}" if options else 'a selected solution option')
    return sentence('; '.join(f'({i}) {text}' for i, text in enumerate(out, 1)))


# --- the change report ------------------------------------------------------------------------------------------

QUESTION = {
    'Engineering evidence checked for this change': 'Is test or inspection evidence linked to this change?',
    'An option meets every requirement': 'Is an option shown to meet every requirement?',
    'Occurrence cause': 'Is the cause proven?',
    'Occurrence cause and escape point': 'Are the cause and the missed check verified?',
    'Escape point (why it was not caught)': 'Is it known why the defect was not caught?',
    'Corrective options selected': 'Has a reviewer selected the corrective options?',
    'Not a repeat of an earlier change': 'Is this change different from earlier changes?',
}
ANSWER = {'met': 'Yes', 'partly met': 'Not yet', 'not met': 'No'}


def answer(check: dict) -> tuple[str, str, str]:
    name, result = str(check.get('check') or ''), str(check.get('result') or '')
    shown = 'To be checked' if name.startswith('Not a repeat') else ANSWER.get(result, result.capitalize())
    basis = re.sub(r'(?i)\bto this case\b', 'to this change', STATUS_CLAUSE.sub('', str(check.get('basis') or '')))
    return QUESTION.get(name, name), shown, sentence(basis.replace('recommended by the agent', 'proposed by EIF').replace('Not shown by the evidence', 'The records do not show it'))


def earlier_result(text: Any) -> str:
    """What EIF recorded on an earlier change or CAPA, in one statement."""
    text = ' '.join(str(text or '').split())
    if not text or text == 'No EIF decision recorded':
        return 'No EIF result on this record.'
    if text.startswith('Disposition: needs evidence'):
        return 'On hold: the evidence was not complete.'
    if text.startswith('Disposition: review required'):
        return 'Passed to engineering review.'
    match = re.match(r'Proposed by the EIF agent on (\S+): (.+?)\. (?:Not yet selected by a reviewer|Assigned reviewer: (.+?) \(Windchill owner\); not yet selected)', text)
    if match:
        options = [o.strip() for o in match.group(2).split(',')]
        pending = f'Assigned reviewer {match.group(3)} has not selected one yet.' if match.group(3) else 'Not yet selected by a reviewer.'
        return f'Option{"s" if len(options) > 1 else ""} {joined(options)} proposed by EIF on {day(match.group(1))}. {pending}'
    match = re.search(r'Occurrence cause: (?:C\d+: )?(.+?)(?: Escape point: (.+))?$', text)
    if match:
        confirmed = text.startswith('Confirmed by')
        missed = match.group(2) or ''
        tail = '' if not missed else ' Why it was not caught: not known.' if missed.lower().startswith(('not shown', 'not confirmed')) else f' Why it was not caught: {sentence(missed)}'
        return f"{'Confirmed' if confirmed else 'Probable'} cause: {plain(match.group(1))}{tail}"
    return sentence(text)


STEP = {'accept': 'Change request accepted', 'authorize': 'Change order authorized', 'execute': 'Processing released'}


def approval_statement(approvals: list[dict]) -> str:
    """Whether a person or the site setting approved; older results did not keep this."""
    if not approvals:
        return 'No approval is recorded.'
    names = joined(sorted({str(a.get('by')) for a in approvals if a.get('by')}))
    ways = {a.get('automatic') for a in approvals}
    if ways == {True}:
        return f'All steps were approved automatically by a site setting, under the name {names}. No person reviewed this assessment before it was issued.'
    if ways == {False}:
        return f'Each step was approved by a person: {names}.'
    if None in ways:
        return 'This result does not record whether the steps were approved by a person or automatically.'
    return 'Some steps were approved automatically by a site setting; the table shows which.'


def assigned_reviewer(owner: str | None, approvals: list[dict]) -> str | None:
    """The Windchill owner named as the person who must review, while no person has. Never worded as a review done."""
    if not owner or any(a.get('automatic') is False for a in approvals):
        return None
    return f'Assigned reviewer: {owner}, the owner of this change in Windchill. Review pending: {owner} has not yet reviewed this assessment.'


def approval_way(approval: dict) -> str:
    return {True: 'Automatic (site setting)', False: 'By a person'}.get(approval.get('automatic'), 'Not recorded')
