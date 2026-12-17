"""Knowledge Companion answers about Windchill CAPAs, changes and polling. Read only, and never worded by a model.

A request to process a record is answered with what would happen; a person confirms it through the process request route.

A named record is read from Windchill at the moment of the question; lists and poller health come from EIF's own
record of the last poll. Every answer says which of the two it used and when."""
from __future__ import annotations

import asyncio
import logging
import os
import re
from datetime import datetime, timezone
from typing import Any

from . import change_workspace

log = logging.getLogger(__name__)
MAX_RECORDS, MAX_ROWS = 4, 25
OTHER_TOPIC = re.compile(r'\b(mappings?|ontolog(?:y|ies)|schemas?|workflows?|definition|means?|meaning)\b', re.I)
POLLING = re.compile(r'\bpoll(?:ing|er|s|ed)?\b|\bwindchill\b.*\b(connect(?:ed|ion)?|reachable|sync(?:ed|ing)?|up to date|last read)\b', re.I)
PROCESS = re.compile(r'^\W*(?:(?:please|can you|could you|i want to|(?:ask|tell)(?: the)? poller to|delegate)\W+)*'
                     r'(?:re-?process|process|re-?run|run|re-?start|start|trigger|retry|redo|re-?read|delegate)\b(?!\s+(?:status|state))', re.I)
CHECK = re.compile(r'\b(?:windchill|eif|capa)\b.*\bagents?\b.*\b(?:check|health\w*|ok|working|running|ready)\b|'
                   r'\b(?:check|run|health|are|is)\b.*\b(?:windchill|eif|capa)\b.*\bagents?\b|\bagents?[ -](?:health[ -])?check\b|'
                   r'\bhealth check\b.*\b(?:windchill|agents?)\b', re.I)
NAMED = re.compile(r'\b(capas?|change requests?|changes?|crs?)\b(?:\s+(?:number|no\.?|id))?[\s#:]*((?=[A-Z0-9-]*\d{4})[A-Z0-9]+(?:-[A-Z0-9]+)*)', re.I)
TOKEN = re.compile(r'(?<![\w.-])(?=[A-Z0-9-]*\d{4})[A-Z0-9]+(?:-[A-Z0-9]+)*(?![\w-])', re.I)
ABOUT_STATUS = re.compile(r'\b(status|states?|stages?|progress|pending|complete[d]?|fail(?:ed|ing|ure)?|done|latest|now|current(?:ly)?|attach\w*|reports?|agents?|'
                          r'process(?:ed|ing)?|updated?|written|results?)\b', re.I)
PLURAL = {'CAPA': re.compile(r'\bcapas\b|\b(?:all|any|every|which|list)\s+capa\b', re.I),
          'CR': re.compile(r'\b(?:changes|change requests|crs)\b', re.I)}
RESULT_FIELDS = {'CAPA': (('EIF_RCA', 'Root cause'), ('EIF_SOLU_OPTIONS', 'Solution options'), ('EIF_RECOMM_OPTION', 'Recommendation')),
                 'CR': (('EIF_IMPACT_SUMMARY', 'Impact summary'),)}
LABEL = {'CAPA': 'CAPA', 'CR': 'Change'}
OUTCOME = {'done': 'Finished', 'waiting': 'Waiting', 'failed': 'Failed', 'not_available': 'Agent not available',
           'no_agent_for_state': 'No agent in this state'}


def _when(value: Any) -> str:
    """A stored time in the server's own time zone, for example 12 Dec 2026 20:18 (UTC+05:30)."""
    try:
        moment = datetime.fromisoformat(str(value).replace('Z', '+00:00')).astimezone()
    except ValueError:
        return 'not recorded'
    offset = moment.strftime('%z')
    return f"{moment:%d %b %Y %H:%M} (UTC{offset[:3]}:{offset[3:5]})"


def _words(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get('Display') or value.get('Value')
    text = str(value or '').strip()
    return text.replace('_', ' ').capitalize() if text.isupper() else text


def cell(value: Any, limit: int = 600) -> str:
    """Table text. EIF fields hold up to 500 characters, so a result is shown whole; anything longer ends with '...'."""
    text = ' '.join(str(value or '').split()).replace('|', ' / ')
    return text if len(text) <= limit else text[:limit].rsplit(' ', 1)[0] + ' ...'


def _kind(word: str) -> str:
    return 'CAPA' if word.lower().startswith('capa') else 'CR'


def intent(question: str, state: dict) -> tuple[str, Any] | None:
    """('process', [(kind, number)]), ('records', [(kind, number)]), ('list', kind), ('check', None), ('polling', None), or None when the question is about something else."""
    if OTHER_TOPIC.search(question):
        return None
    process = state.get('process') or {}
    status = bool(ABOUT_STATUS.search(question))
    named = [(_kind(word), number.upper()) for word, number in NAMED.findall(question)]
    taken = {number for _, number in named}
    for token in (t.upper() for t in TOKEN.findall(question)):   # a number on its own counts only when EIF knows it
        if token not in taken:
            known = [(kind, token) for kind in ('CAPA', 'CR') if f'{kind}:{token}' in process]
            named += known[:1] if len(known) == 1 else known
    if named and PROCESS.search(question):
        return 'process', list(dict.fromkeys(named))
    # A change EIF does not track is answered here only when its status is asked; otherwise the graph is searched.
    tracked = state.get('changes') or {}
    named = [item for item in dict.fromkeys(named) if item[0] == 'CAPA' or status or item[1] in tracked]
    if named:
        return 'records', named[:MAX_RECORDS]
    if CHECK.search(question):
        return 'check', None
    if POLLING.search(question):
        return 'polling', None
    for kind, plural in PLURAL.items():
        if plural.search(question) and (status and (kind == 'CAPA' or re.search(r'windchill|eif', question, re.I)) or _filters(question, kind, state)[0]):
            return 'list', kind
    return None


def _filters(question: str, kind: str, state: dict) -> tuple[set[str], set[str]]:
    """Windchill states and EIF outcomes (failed, pending, completed) named in the question."""
    states = {str(e.get('state')) for e in (state.get('process') or {}).values() if e.get('kind') == kind and e.get('state')}
    states = {s for s in states if re.search(rf'\b{re.escape(s)}\b', question, re.I) and not (s.lower() == 'open' and kind == 'CR' and 'windchill' not in question.lower())}
    rest = question
    for name in states:
        rest = re.sub(rf'\b{re.escape(name)}\b', ' ', rest, flags=re.I)
    outcomes = {name for name, pattern in (('FAILED', r'\bfail(?:ed|ing|ures?)?\b'), ('PENDING', r'\bpending\b'), ('COMPLETED', r'\b(?:completed?|done|finished)\b'))
                if re.search(pattern, rest, re.I)}
    return states, outcomes


def poll_seconds() -> int:
    return int(float(os.getenv('WINDCHILL_MCP_POLL_SECONDS', '').strip() or 120))


def _health(state: dict) -> tuple[bool, str]:
    health = state.get('health') or {}
    last = health.get('last_success_at')
    interval = poll_seconds()
    if health.get('error'):
        cause = ' The gateway answers, but the Windchill server behind it may be stopped or unreachable.' if 'stopped or unreachable' in health['error'] else ''
        return False, f"Polling is failing since {_when(health.get('failing_since'))}. The last successful poll was {_when(last) if last else 'never'}.{cause}"
    if not last:
        return False, 'EIF has no completed Windchill poll on record.'
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(last.replace('Z', '+00:00'))).total_seconds()
    if age > max(5 * interval, 600):   # one cycle may wait for an agent run
        return False, f'Polling looks stopped: the last successful poll was {_when(last)}, and EIF should read Windchill every {interval} seconds.'
    return True, f'Polling is working. EIF reads Windchill every {interval} seconds; the last successful poll was {_when(last)}.'


async def _live(kind: str, number: str) -> dict | None:
    """The record as Windchill holds it now; None when Windchill has no record with this number. Raises when it cannot be read."""
    from backend.windchill_mcp import contract
    from .change_intelligence_routes import _windchill_reader
    async with asyncio.timeout(float(os.getenv('COMPANION_WINDCHILL_TIMEOUT_SECONDS', '').strip() or 20)):
        _, read = await _windchill_reader()
        rows = await read(*contract.record_attachments([number], kind))
    return next((row for row in rows if str(row.get('Number') or '').upper() == number), None)


def _next_step(entry: dict, state_name: str, status: str) -> str:
    if status.upper() == 'PENDING' and entry.get('agent') in ('rca', 'solution') and entry.get('state') == state_name:
        return 'The status is Pending: EIF is writing a result now, or runs the agent at its next poll.'
    if entry.get('status') == 'failed':
        return 'The agent run failed. EIF tries up to 3 times, then waits until the record is edited.'
    return ''


def _record_text(kind: str, number: str, entry: dict, row: dict | None, live: str, state: dict) -> str:
    title = (row or {}).get('Name') or entry.get('title') or ''
    lines = [f"**{LABEL[kind]} {number}**" + (f' {title}' if title else ''), '', '| Item | Value |', '|---|---|']

    def add(name, value):
        if value:
            lines.append(f'| {name} | {cell(str(value))} |')
    name = _words((row or {}).get('State')) or entry.get('state') or ''
    status = _words((row or {}).get('EIF_STATUS')) if row else _words((entry.get('eif_attributes') or {}).get('status'))
    add('State in Windchill', name)
    add('EIF status', status or 'Not set')
    if entry:
        ran = entry.get('agent_label') or ''
        add('EIF agent', f"{ran + ': ' if ran and entry.get('agent') else ''}{entry.get('detail') or OUTCOME.get(entry.get('status'), '')}")
        add('Last agent run', _when(entry['checked_at']) if entry.get('checked_at') else '')
    if kind == 'CR' and number in (state.get('changes') or {}):
        change = change_workspace.change(number, state)
        add('EIF stage', f"{change['stage']}. {change['next_action']}")
        add('Affected parts and documents', ', '.join(change['affected_parts']))
    if row:
        for field, label in RESULT_FIELDS[kind]:
            add(label, row.get(field))
        files = sorted(str(a.get('FileName')) for a in row.get('Attachments') or [] if a.get('FileName'))
        add('Attachments', ', '.join(files) or 'None')
        missing = sorted(set(entry.get('eif_attached') or []) - set(files))
        add('Missing attachments', ', '.join(missing))
        add('Last changed in Windchill', _when(row['LastModified']) if row.get('LastModified') else '')
    notes = [live]
    waiting = _pending(kind, number, state)
    if waiting:
        notes.append(f"Processing was requested by {waiting['by']} at {_when(waiting['at'])} and has not finished.")
    elif (entry.get('request') or {}).get('refused'):
        notes.append(f"The last processing request was not carried out: {entry['request']['refused']}")
    if row and entry.get('state') and name and entry['state'] != name:
        notes.append(f"EIF last saw this record in state {entry['state']} and picks up the change at its next poll.")
    if not entry:
        notes.append('EIF has not processed this record yet.')
    step = _next_step(entry, name, status)
    return '\n'.join(lines) + '\n\n' + ' '.join([*notes, *([step] if step else [])])


def _pending(kind: str, number: str, state: dict) -> dict | None:
    from backend.windchill_mcp import process_requests
    try:
        return process_requests.pending(change_workspace._state_path(), state, kind, number)
    except OSError:
        return None


WRITES = {'rca': 'The root cause fields and EIF_STATUS of this CAPA are replaced in Windchill, and a new report is attached. An accepted result is approved automatically under the CAPA owner.',
          'solution': 'The solution fields and EIF_STATUS of this CAPA are replaced in Windchill, and a new report is attached. An accepted result is approved automatically under the CAPA owner.',
          'impact': 'EIF reads the change again. New content starts a new impact assessment with the usual approvals; unchanged content is not assessed again.'}
SUMMARY_WRITES = 'EIF drafts the summary report again. A person approves it in EIF.'


async def plan(kind: str, number: str) -> dict[str, Any]:
    """What the poller would do with this record now: {eligible, reason} and, when eligible, agent, state and effect."""
    from backend.windchill_mcp import contract, orchestrator
    name = f'{LABEL[kind]} {number}'

    def no(reason):
        return {'eligible': False, 'kind': kind, 'number': number, 'reason': reason}
    if not contract.NUMBER.match(number):
        return no(f'{name} is not a valid number.')
    if os.getenv('WINDCHILL_ORCHESTRATOR_ENABLED', 'false').strip().lower() != 'true':
        return no('Automatic agents are switched off (WINDCHILL_ORCHESTRATOR_ENABLED), so the poller cannot process a record.')
    try:
        state = await asyncio.to_thread(change_workspace.load_state)
        row = await _live(kind, number)
    except Exception as exc:  # noqa: BLE001 - nothing is started on an unknown state
        log.warning('Processing plan for %s: %s', name, type(exc).__name__)
        return no(f'{name} could not be read from Windchill just now, so nothing was started. Try again later.')
    if row is None:
        return no(f'Windchill has no {name}.')
    healthy, health = _health(state)
    if not healthy:
        return no(health + ' A request would not be picked up.')
    value, display = orchestrator._state(row)
    shown = display or value
    rule = orchestrator.rule_for(kind, value, display)
    if not rule:
        states = sorted({s.replace('_', ' ').capitalize() for r in orchestrator.RULES if r.kind == kind for s in r.states})
        return no(f"{name} is in {shown}, and no EIF agent runs in that state. Agents run in: {', '.join(states)}.")
    waiting = _pending(kind, number, state)
    if waiting:
        return no(f"{name} was already requested by {waiting['by']} at {_when(waiting['at'])} and has not finished.")
    if rule.agent in ('capa_summary', 'change_summary'):
        from .summary_agent import Store
        try:
            stored = await asyncio.to_thread(lambda: Store().get(kind, number))
        except Exception:  # noqa: BLE001
            return no('The stored summary report could not be checked, so nothing was started.')
        if stored and (stored.get('approval') or stored.get('accepted')):
            return no(f'{name} already has an accepted summary report; running the agent again would replace it.')
    return {'eligible': True, 'kind': kind, 'number': number, 'title': str(row.get('Name') or '')[:300], 'state': shown, 'agent': rule.agent,
            'agent_label': rule.label, 'effect': WRITES.get(rule.agent, SUMMARY_WRITES), 'eif_status': _words(row.get('EIF_STATUS')) or 'Not set'}


async def _process_answer(items: list[tuple[str, str]]) -> dict[str, Any]:
    if len(items) > 1:
        names = ', '.join(f'{LABEL[k]} {n}' for k, n in items)
        return _result([], [f'Ask for one record at a time. You named {names}.'])
    found = await plan(*items[0])
    if not found['eligible']:
        return _result([], ['Not started. ' + found['reason']])
    name = f"{LABEL[found['kind']]} {found['number']}"
    text = (f"**Process {name}** {found['title']}\n\n| Item | Value |\n|---|---|\n| State in Windchill | {cell(found['state'])} |\n"
            f"| EIF status now | {cell(found['eif_status'])} |\n| Agent that runs | {cell(found['agent_label'])} |\n| What changes | {cell(found['effect'])} |\n\n"
            f"Nothing has started. Confirm below to hand this to the poller; it starts within about {poll_seconds()} seconds, after any agent that is already running.")
    result = _result([_evidence(f"windchill:{found['kind']}:{found['number']}:request", f'Process {name}', text)], [])
    action = {key: found[key] for key in ('kind', 'number', 'agent', 'agent_label', 'state')}
    result['retrieval']['action'] = {'type': 'process_windchill_record', **action}
    return result


async def _stored(path: str) -> dict | None:
    """The result EIF holds for 'rca/CAPA/<number>' or 'solution/CAPA/<number>'."""
    from . import rca_agent, solution_agent
    agent, _, number = path.split('/')
    return await asyncio.to_thread(lambda: rca_agent.Store().get('CAPA', number) if agent == 'rca' else solution_agent.Store().get(number))


async def _records(items: list[tuple[str, str]], state: dict) -> tuple[list[dict], list[str]]:
    evidence, absent = [], []

    async def one(kind, number):
        entry = (state.get('process') or {}).get(f'{kind}:{number}') or {}
        try:
            row = await _live(kind, number)
        except Exception as exc:  # noqa: BLE001 - the last poll still answers, and the answer says so
            log.warning('Companion could not read %s %s from Windchill: %s', kind, number, type(exc).__name__)
            if not entry:
                return number, None, f'{LABEL[kind]} {number} could not be checked: Windchill did not answer, and EIF has no record of it.'
            return number, _record_text(kind, number, entry, None, 'Windchill did not answer just now, so this is what EIF saw at its last poll ('
                                        + _when((state.get('health') or {}).get('last_success_at')) + ').', state), ''
        if row and kind == 'CAPA':
            from backend.windchill_mcp.attribute_sync import with_current_review
            try:
                row = await with_current_review(row, number, _stored)
            except Exception as exc:  # noqa: BLE001 - the Windchill text is shown as it is
                log.warning('EIF result of CAPA %s could not be checked for a review: %s', number, type(exc).__name__)
        if row is None:
            return number, None, f'Windchill has no {LABEL[kind]} {number}.' + (' EIF processed it earlier; it may have been deleted.' if entry else '')
        return number, _record_text(kind, number, entry, row, f'Read from Windchill at {_when(datetime.now(timezone.utc).isoformat())}.', state), ''
    for (kind, _), (number, text, problem) in zip(items, await asyncio.gather(*(one(*item) for item in items))):
        if text:
            evidence.append(_evidence(f'windchill:{kind}:{number}', f'{LABEL[kind]} {number}', text))
        else:
            absent.append(problem)
    return evidence, absent


def _list_text(question: str, kind: str, state: dict) -> str:
    states, outcomes = _filters(question, kind, state)

    def outcome(e):
        return str((e.get('eif_attributes') or {}).get('status') or '').upper()

    def wanted(e):
        failed = 'FAILED' in outcomes and (e.get('status') == 'failed' or outcome(e) == 'FAILED')
        return (not states or e.get('state') in states) and (not outcomes or failed or any(outcome(e).startswith(o) for o in outcomes - {'FAILED'}))
    everything = [e for e in (state.get('process') or {}).values() if e.get('kind') == kind]
    rows = sorted((e for e in everything if wanted(e)), key=lambda e: str(e.get('number')))
    named = ', '.join([*(f'state {s}' for s in sorted(states)), *(f'EIF status {o.capitalize()}' for o in sorted(outcomes))])
    plural = 'CAPA(s)' if kind == 'CAPA' else 'change(s)'
    text = f"{len(rows)} of {len(everything)} {plural}" + (f' with {named}' if named else '') + '.'
    if rows:
        text += '\n\n| Number | Title | State | EIF status | Agent result |\n|---|---|---|---|---|'
        for e in rows[:MAX_ROWS]:
            text += (f"\n| {cell(str(e.get('number')))} | {cell(str(e.get('title') or ''))} | {cell(str(e.get('state') or ''))} | "
                     f"{cell(_words(outcome(e)) or 'Not set')} | {cell(str(e.get('detail') or ''))} |")
    if len(rows) > MAX_ROWS:
        text += f'\n\nShowing the first {MAX_ROWS}.'
    return text + f"\n\nEIF status is the last one EIF wrote; ask about one {LABEL[kind]} by number to read it from Windchill now. " + _health(state)[1]


async def _check_text() -> str:
    """The same read-only agent check as Admin > Health check. It runs no agent and writes nothing."""
    from .change_intelligence_routes import agent_check
    result = await agent_check()
    counts, words = result['counts'], {'FAIL': 'Failed', 'WARN': 'Warning', 'PASS': 'Passed'}
    rows = sorted(result['rows'], key=lambda r: list(words).index(r['outcome']))
    text = (f"Windchill agent check: {counts['PASS']} passed, {counts['WARN']} warning(s), {counts['FAIL']} failed. "
            f"Checked at {_when(result['checked_at'])}.\n\n| Result | Check | Detail |\n|---|---|---|")
    return text + ''.join(f"\n| {words[r['outcome']]} | {cell(r['hop'])} | {cell(r['detail'])} |" for r in rows) + '\n\nNo agent was run and nothing was written.'


def _evidence(identifier: str, label: str, text: str) -> dict:
    return {'resource_id': identifier, 'label': label, 'description': text, 'source': 'windchill-process-status', 'evidence_type': 'application_record'}


async def answer(question: str) -> dict[str, Any] | None:
    """The Companion's answer, or None when the question is not about Windchill records or polling."""
    if os.getenv('WINDCHILL_MCP_ENABLED', 'false').strip().lower() != 'true':
        return None
    try:
        state = await asyncio.to_thread(change_workspace.load_state)
    except (OSError, ValueError):
        state = {}
    found = intent(question, state)
    if found is None:   # a question about the decisions on a part is answered from EIF's decision records
        from . import part_decisions
        return await asyncio.to_thread(part_decisions.answer, question, state, change_workspace.lessons_for_parts)
    what, value = found
    problems: list[str] = []
    if what == 'process':
        return await _process_answer(value)
    if what == 'records':
        evidence, problems = await _records(value, state)
    elif what == 'list':
        evidence = [_evidence(f'windchill:{value}:list', 'Windchill quality process', _list_text(question, value, state))]
    elif what == 'check':
        try:
            evidence = [_evidence('windchill:agent-check', 'Windchill agent check', await _check_text())]
        except Exception as exc:  # noqa: BLE001 - reported; polling health still answers
            log.warning('Companion agent check failed: %s', type(exc).__name__)
            evidence, problems = [], ['The Windchill agent check could not be completed. ' + _health(state)[1]]
    else:
        evidence = [_evidence('windchill:polling', 'Windchill polling', _health(state)[1])]
    return _result(evidence, problems)


def _result(evidence: list[dict], problems: list[str]) -> dict[str, Any]:
    text = '\n\n'.join([*(f"{e['description']} [evidence:{e['resource_id']}]" for e in evidence), *problems])
    return {'status': 'grounded' if evidence else 'no_evidence', 'answerable': bool(evidence), 'response': text, 'evidence': evidence,
            'sources': ['windchill-process-status'] if evidence else [],
            'retrieval': {'answer_scope': 'windchill_process_status', 'semantic_entailment_verified': False},
            'generation': {'enabled': False, 'status': 'not_requested'}}
