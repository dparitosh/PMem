"""Starts the EIF agent for each Windchill CAPA and change according to its lifecycle state (the quality process).

| Object | Windchill state            | Agent                          | Output                                 |
|--------|----------------------------|--------------------------------|----------------------------------------|
| CAPA   | Investigation              | RCA agent                      | Investigation outcome                  |
| CAPA   | Plan                       | Solution recommendation agent  | Solution options and recommendation    |
| Change | Open                       | Impact analysis agent          | Change impact assessment               |
| Change | Resolved (post audit)      | Learning agent (data)          | Change summary report                  |
| CAPA   | Closure (post effectiveness)| Learning agent (data)         | CAPA summary report                    |

Runs inside the poller each cycle (WINDCHILL_ORCHESTRATOR_ENABLED=true). Reads Windchill only. An agent runs once per
record, state and Windchill edit: the same record in the same state runs again only after it is edited. The
progress of every record is kept in the poller state under `process`, so a restart does not repeat work.
Agent output is a draft for people to review; nothing here approves or writes anything. Approved results are
written back to the EIF attributes by attribute_sync (WINDCHILL_ATTRIBUTE_WRITE_ENABLED=true only).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

import httpx

from . import contract, event_sync

log = logging.getLogger('eif.windchill_orchestrator')


@dataclass(frozen=True)
class Rule:
    kind: str          # CAPA or CR
    states: tuple      # Windchill state values (upper case) that start the agent
    agent: str
    label: str
    output: str


# Default Windchill states per agent. Each customer's Windchill workflow may name them differently: override with
# WINDCHILL_STATES_<AGENT> (comma-separated internal values or display names), e.g. WINDCHILL_STATES_IMPACT=AI_PENDING.
DEFAULT_RULES = (
    Rule('CAPA', ('INVESTIGATION',), 'rca', 'RCA agent', 'Investigation outcome'),
    # Windchill team's agent sheet, 2026-12-12: the solution agent runs in Plan, no longer in Implementation.
    Rule('CAPA', ('PLAN',), 'solution', 'Solution recommendation agent', 'Solution options and recommendation'),
    # The Windchill team's CR state for EIF (display name AI_PENDING, 2026-12-11); a plain Open CR does not start it.
    Rule('CR', ('AI_PENDING',), 'impact', 'Impact analysis agent', 'Change impact assessment'),
    Rule('CR', ('RESOLVED',), 'change_summary', 'Learning agent (data)', 'Change summary report'),
    Rule('CAPA', ('CLOSURE', 'CLOSED'), 'capa_summary', 'Learning agent (data)', 'CAPA summary report'),
)


def configured_rules(env=None) -> tuple:
    """The rules with any WINDCHILL_STATES_<AGENT> override applied. An override with no usable state is refused,
    so a typo cannot silently switch an agent off."""
    env = os.environ if env is None else env
    rules = []
    for rule in DEFAULT_RULES:
        name = f'WINDCHILL_STATES_{rule.agent.upper()}'
        raw = env.get(name, '')
        if raw.strip():
            states = tuple(dict.fromkeys(_key(x) for x in raw.split(',') if _key(x)))
            if not states or any(not re.fullmatch(r'[A-Z0-9_]{2,60}', x) for x in states):
                raise ValueError(f'{name} must list Windchill state names, separated by commas.')
            rule = Rule(rule.kind, states, rule.agent, rule.label, rule.output)
        rules.append(rule)
    return tuple(rules)


def _attempts(env=None) -> int:
    env = os.environ if env is None else env
    raw = env.get('WINDCHILL_AGENT_MAX_ATTEMPTS', '').strip()
    if not raw:
        return 3
    if not raw.isdigit() or not 1 <= int(raw) <= 20:
        raise ValueError('WINDCHILL_AGENT_MAX_ATTEMPTS must be a whole number from 1 to 20.')
    return int(raw)


SOURCES = {'CAPA': {'domain': 'CAPA', 'entity_set': 'CAPAs'},
           'CR': {'domain': 'ChangeMgmt', 'entity_set': 'ChangeRequests'}}

# agent -> async (number, settings, state) -> (status, detail). Status: done, waiting, failed, not_available.
Runner = Callable[[str, Any, dict], Awaitable[tuple[str, str]]]


def _state(row: dict) -> tuple[str, str]:
    value = row.get('State')
    if isinstance(value, dict):
        return str(value.get('Value') or '').upper(), str(value.get('Display') or value.get('Value') or '')
    return str(value or '').upper(), str(value or '')


HEX64 = re.compile(r'[0-9a-f]{64}')
# Not the record's content: EIF's own write-back, Windchill bookkeeping (attachments and reservations change these).
# Bump when NOT_CONTENT or content_fingerprint changes, and keep the previous definition in PREVIOUS_NOT_CONTENT:
# a fingerprint stored under an older definition is adopted without a run only when the record's content is the
# same under that definition, so a definition change never re-runs finished agents and a real edit still does.
FINGERPRINT_VERSION = 2
NOT_CONTENT = ('EIF_', '@', 'LastModified', 'ModifiedBy', 'ReservedBy', 'IsReservedByMe', 'Ai', 'AI_')  # Ai*: Windchill's own AI jobs
PREVIOUS_NOT_CONTENT = (('EIF_', '@', 'LastModified', 'ModifiedBy', 'ReservedBy', 'IsReservedByMe'),)


def content_fingerprint(row: dict, not_content: tuple[str, ...] = NOT_CONTENT) -> str:
    """Fingerprint of what a user edits on the record, so EIF's own writes and attachments start no new agent run."""
    content = {k: v for k, v in row.items() if not k.startswith(not_content)}
    return hashlib.sha256(json.dumps(content, sort_keys=True, default=str).encode()).hexdigest()


def unchanged_under_old_definition(stored: str, row: dict) -> bool:
    """True when a stored value from an older scheme (a LastModified time, or an older fingerprint) matches the row."""
    if not HEX64.fullmatch(stored or ''):
        return bool(stored) and stored == str(row.get('LastModified') or '')
    return any(stored == content_fingerprint(row, old) for old in PREVIOUS_NOT_CONTENT)


RESET_AGENTS = ('rca', 'solution')   # CAPA agents; a change's result comes from Change Control, not from a new run


def reset_to_pending(entry: dict, row: dict) -> bool:
    """True when someone set EIF_STATUS back to PENDING in Windchill after EIF wrote a final status: run again.
    EIF's own PENDING (a write still in progress or failing) is not a reset, and one reset starts one run."""
    status = row.get('EIF_STATUS')
    value = status.get('Value') or status.get('Display') if isinstance(status, dict) else status
    written = str((entry.get('eif_attributes') or {}).get('status') or '')
    return (entry.get('agent') in RESET_AGENTS and _key(value) == 'PENDING' and written.startswith(('COMPLETED', 'FAILED'))
            and not any(entry.get(k) for k in ('eif_progress', 'eif_attribute_failures', 'eif_reset')))


def start_over(entry: dict) -> None:
    """Run the record's agent once more and write its result and report again, even if the result is the same."""
    entry['eif_reset'] = now()
    if entry.get('eif_attributes'):
        entry['eif_attributes'] = {**entry['eif_attributes'], 'digest': None}
    entry.pop('eif_attached', None)   # attached again, unless Windchill still lists it
    for key in ('eif_progress', 'eif_attribute_failures'):
        entry.pop(key, None)


def take_request(state: dict, key: str, rule: 'Rule | None', entry: dict, display: str) -> bool:
    """True when a person asked for this record and it is still in a state for the agent they confirmed."""
    request = (state.get('process_requests') or {}).pop(key, None)
    if not request:
        return False
    entry['request'] = request
    if rule and rule.agent == request['agent']:
        return True
    entry['request'] = {**request, 'refused': f'The record moved to {display} before EIF could start.'}
    log.warning('%s: the request by %s was not carried out; the record is now in %s.', key, request['by'], display)
    return False


def _key(text: str) -> str:
    return re.sub(r'[\s-]+', '_', str(text or '').strip()).upper()


RULES = configured_rules()
# Definition version of each agent: raise it when a change to the agent's evidence, prompt or checks could turn an
# earlier failure into a result. A record that gave up under an older version runs once more; finished results are
# kept. A missing value in stored progress counts as version 1.
AGENT_VERSIONS = {'rca': 1, 'solution': 1, 'impact': 1,
                  'change_summary': 6, 'capa_summary': 6}   # 2: real part numbers and retries (2026-12-17); 3: a model outage waits; 4: no parts, no lessons; 5: "not shown" sections; 6: "not shown" outcome


def retry_after_update(entry: dict, agent: str) -> bool:
    """True, and the attempts are reset, when the record gave up under an older definition of its agent."""
    if entry.get('status') != 'failed' or entry.get('attempts', 0) < MAX_ATTEMPTS:
        return False
    if entry.get('agent_version', 1) >= AGENT_VERSIONS.get(agent, 1):
        return False
    entry['attempts'] = 0
    return True


MAX_ATTEMPTS = _attempts()


def cycle_seconds(env=None) -> int:
    """Time one poller cycle may spend starting agents (WINDCHILL_AGENT_CYCLE_SECONDS, 0 = no limit). A run that has
    started always finishes, and each cycle starts at least one; records not started wait for the next cycle with their progress kept."""
    env = os.environ if env is None else env
    raw = env.get('WINDCHILL_AGENT_CYCLE_SECONDS', '').strip()
    if not raw:
        return 900
    if not raw.isdigit() or int(raw) > 86400:
        raise ValueError('WINDCHILL_AGENT_CYCLE_SECONDS must be a whole number of seconds from 0 to 86400.')
    return int(raw)   # a failing agent is tried at most this often per record edit (then it waits for an edit)


def rule_for(kind: str, state_value: str, display: str = '') -> Rule | None:
    """The rule for a record's state, matched on its internal value or its display name ('AI Pending',
    'AI-PENDING' and 'AI_PENDING' all match AI_PENDING)."""
    names = {_key(state_value), _key(display)} - {''}
    return next((r for r in RULES if r.kind == kind and names & set(r.states)), None)


UNREACHABLE = 'Windchill is not reachable; the agent runs again on the next cycle.'
MODEL_UNAVAILABLE = 'The language model is unavailable; the agent runs again on the next cycle without using an attempt.'


def now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


async def run_rca(number: str, settings: Any, state: dict, transport: httpx.AsyncBaseTransport | None = None) -> tuple[str, str]:
    """CAPA in Investigation: the RCA agent drafts cited causes (stored in EIF for the quality reviewer)."""
    if not settings.read_token:
        return 'failed', 'GRAPH_READ_TOKEN is needed to start the RCA agent.'
    async with httpx.AsyncClient(timeout=600, transport=transport) as http:
        response = await http.post(f"{settings.agentic_base.rstrip('/')}/api/v1/change-intelligence/rca/CAPA/{number}",
                                   headers={'Authorization': f'Bearer {settings.read_token}'})
    if response.status_code == 503:
        return 'waiting', UNREACHABLE
    if response.status_code != 200:
        return 'failed', f'RCA agent returned HTTP {response.status_code}.'
    body = response.json() or {}
    if body.get('model_unavailable'):
        return 'waiting', MODEL_UNAVAILABLE
    if body.get('accepted'):
        return 'done', f"Draft ready for review: {len((body.get('analysis') or {}).get('causes') or [])} causes, {len(body.get('evidence') or [])} evidence items."
    return 'done', f"Evidence collected ({len(body.get('evidence') or [])} items); no draft: {body.get('error') or ' '.join(body.get('problems') or [])}"[:300]


async def run_solution(number: str, settings: Any, state: dict, transport: httpx.AsyncBaseTransport | None = None) -> tuple[str, str]:
    """CAPA in Plan: solution options per cause, with the parts and assemblies they touch (needs the RCA)."""
    if not settings.read_token:
        return 'failed', 'GRAPH_READ_TOKEN is needed to start the solution agent.'
    url = f"{settings.agentic_base.rstrip('/')}/api/v1/change-intelligence/solution/CAPA/{number}"
    auth = {'Authorization': f'Bearer {settings.read_token}'}
    async with httpx.AsyncClient(timeout=600, transport=transport) as http:
        response = await http.post(url, headers=auth)
    if response.status_code == 409:
        # Reached Plan without an RCA: run it first, then the options.
        status, detail = await run_rca(number, settings, state, transport)
        if status != 'done':
            return status, f'Root cause analysis first: {detail}'
        async with httpx.AsyncClient(timeout=600, transport=transport) as http:
            response = await http.post(url, headers=auth)
        if response.status_code == 409:
            return 'done', f'No options: the root cause analysis has no accepted draft yet ({detail})'[:300]
    if response.status_code == 503:
        return 'waiting', UNREACHABLE
    if response.status_code != 200:
        return 'failed', f'Solution agent returned HTTP {response.status_code}.'
    body = response.json() or {}
    if body.get('model_unavailable'):
        return 'waiting', MODEL_UNAVAILABLE
    if body.get('accepted'):
        sol = body.get('solution') or {}
        return 'done', f"Options ready for review: {len(sol.get('options') or [])} options, recommended {', '.join((sol.get('recommendation') or {}).get('options') or [])}."
    return 'done', f"No accepted options: {body.get('error') or ' '.join(body.get('problems') or [])}"[:300]


def _summary_runner(kind: str):
    async def run(number: str, settings: Any, state: dict, transport: httpx.AsyncBaseTransport | None = None) -> tuple[str, str]:
        """Change Resolved / CAPA Closure: the learning agent drafts the summary report and lessons for review."""
        if not settings.read_token:
            return 'failed', 'GRAPH_READ_TOKEN is needed to start the learning agent.'
        async with httpx.AsyncClient(timeout=600, transport=transport) as http:
            response = await http.post(f"{settings.agentic_base.rstrip('/')}/api/v1/change-intelligence/summary/{kind}/{number}",
                                       headers={'Authorization': f'Bearer {settings.read_token}'})
        if response.status_code == 503:
            return 'waiting', UNREACHABLE
        if response.status_code != 200:
            return 'failed', f'Learning agent returned HTTP {response.status_code}.'
        body = response.json() or {}
        if body.get('model_unavailable'):
            return 'waiting', MODEL_UNAVAILABLE
        if body.get('accepted'):
            r = body.get('report') or {}
            return 'done', f"Report ready for review: outcome {(r.get('outcome') or {}).get('value')}, {len(r.get('lessons') or [])} lessons."
        # Not accepted: 'failed', so it is tried again (at most MAX_ATTEMPTS per record edit) and shows as not done.
        return 'failed', f"No accepted report: {body.get('error') or ' '.join(body.get('problems') or [])}"[:300]
    return run


async def run_impact(number: str, settings: Any, state: dict, transport=None) -> tuple[str, str]:
    """Change Open: the impact assessment runs through the change event (poller), after approval in Change Control."""
    item = state.get('changes', {}).get(number)
    failure = (state.get('submit_failures') or {}).get(number)
    if not item and failure:
        # Not re-queued: it fails the same way until the change is edited in Windchill (an edit clears this).
        return 'failed', f"Not submitted to EIF: {failure.get('detail')}"[:300]
    if not item:
        # Open but never seen as an edit (for example last edited before the poller started): read it on the next cycle.
        from . import poller
        poller.request_reread(settings, [number])
        return 'waiting', 'Queued as a change event; the next poll records it.'
    stage = item.get('stage')
    if stage in ('outcome_written', 'attached'):
        return 'done', f'Impact assessment written ({stage}).'
    if stage == 'awaiting_approval':
        return 'waiting', 'Waiting for approval in Change Control.'
    return 'waiting', f'Change event at stage {stage}.'


async def not_available(number: str, settings: Any, state: dict, transport=None) -> tuple[str, str]:
    return 'not_available', 'This agent is not built yet; the record is tracked and runs when it is.'


RUNNERS: dict[str, Runner] = {'rca': run_rca, 'impact': run_impact, 'solution': run_solution,
                              'change_summary': _summary_runner('CR'), 'capa_summary': _summary_runner('CAPA')}


def _save(settings: Any, state: dict) -> None:
    path = getattr(settings, 'state_file', None)
    if path:
        from .poller import save_state
        save_state(path, state)


async def cycle(settings: Any, state: dict, headers: dict[str, str], transport: httpx.AsyncBaseTransport | None = None,
                agent_transport: httpx.AsyncBaseTransport | None = None, runners: dict[str, Runner] | None = None) -> dict[str, int]:
    """One pass over all CAPAs and change requests. Returns counts by status."""
    runners = runners or RUNNERS
    process = state.setdefault('process', {})
    counts: dict[str, int] = {}
    limit, began, ran = cycle_seconds(), datetime.now(timezone.utc), False
    for kind, source in SOURCES.items():
        try:
            rows = await event_sync.read_all(settings.mcp_url, contract.TOOL_QUERY, dict(source), headers, transport)
        except Exception as exc:  # one unreadable set leaves the other in place; tried again next cycle
            log.warning('%s records could not be read: %s', kind, type(exc).__name__)
            continue
        # Longest since its last run first, so records left for the next cycle are not always last.
        rows = sorted(rows, key=lambda r: str((process.get(f"{kind}:{r.get('Number')}") or {}).get('checked_at') or ''))
        for row in rows:
            number = str(row.get('Number') or '')
            if not contract.NUMBER.match(number):
                continue
            value, display = _state(row)
            rule = rule_for(kind, value, display)
            key = f'{kind}:{number}'
            entry = process.get(key) or {}
            entry.update(kind=kind, number=number, title=str(row.get('Name') or '')[:300], state=display or value)
            if row.get('ID'):
                entry['oid'] = str(row['ID'])
            if row.get('@odata.type'):
                entry['odata_type'] = str(row['@odata.type'])
            if row.get('CreatedBy'):
                entry['owner'] = str(row['CreatedBy'])[:128]  # approves agent results (agentic orchestration)
            requested = take_request(state, key, rule, entry, display or value)
            if not rule:
                entry.update(agent=None, status='no_agent_for_state', detail=f'No agent runs in state {display or value}.')
                process[key] = entry
                continue
            modified = content_fingerprint(row)
            same = entry.get('agent') == rule.agent and entry.get('modified') == modified
            if not same and entry.get('agent') == rule.agent and entry.get('fingerprint_version') != FINGERPRINT_VERSION \
                    and unchanged_under_old_definition(str(entry.get('modified') or ''), row):
                # Recorded under an older scheme and not edited since: adopt the current fingerprint without a new run.
                entry['modified'], entry['fingerprint_version'], same = modified, FINGERPRINT_VERSION, True
            if same and entry.get('status') != 'waiting' and reset_to_pending(entry, row):
                log.info('%s %s (%s): EIF_STATUS was set back to Pending in Windchill; %s runs again.', kind, number, display, rule.label)
                same = False
                start_over(entry)
            if requested:
                log.info('%s %s (%s): %s runs on request of %s.', kind, number, display, rule.label, entry['request']['by'])
                same = False
                if rule.agent == 'impact':   # its result comes from the change event, so the change is read again
                    from . import poller
                    poller.request_reread(settings, [number])
                elif rule.agent in RESET_AGENTS:
                    start_over(entry)
            if same and retry_after_update(entry, rule.agent):
                log.info('%s %s (%s): %s gave up under an older version; it runs again (version %d).', kind, number, display,
                         rule.label, AGENT_VERSIONS[rule.agent])
            # Finished, or not built yet: wait for an edit or a new state. Waiting or failed: check again.
            if not same and rule.agent == 'impact':
                (state.get('submit_failures') or {}).pop(number, None)  # edited: try the submit again
            built_since = entry.get('status') == 'not_available' and runners[rule.agent] is not not_available
            if same and not built_since and (entry.get('status') in ('done', 'not_available') or
                         (entry.get('status') == 'failed' and entry.get('attempts', 0) >= MAX_ATTEMPTS)):
                counts[entry['status']] = counts.get(entry['status'], 0) + 1
                continue
            if limit and ran and (datetime.now(timezone.utc) - began).total_seconds() >= limit:
                if requested:   # kept for the next cycle, so the person's request is not lost
                    state.setdefault('process_requests', {})[key] = entry.pop('request')
                process[key] = entry
                counts['next_cycle'] = counts.get('next_cycle', 0) + 1
                continue
            ran = True   # every cycle starts at least one agent
            attempt = (entry.get('attempts', 0) + 1) if same and entry.get('status') == 'failed' else 1
            started = datetime.now(timezone.utc)
            if entry.get('status') != 'waiting' or not same:
                log.info('%s %s (%s): %s started (attempt %d of %d).', kind, number, display, rule.label, attempt, MAX_ATTEMPTS)
            try:
                status, detail = await runners[rule.agent](number, settings, state, agent_transport)
            except (httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError) as exc:
                # EIF's agent service is stopped or restarting: an outage, not a failed run
                status, detail = 'waiting', f'The EIF agent service is not reachable ({type(exc).__name__}); the agent runs again on the next cycle.'
            except (httpx.HTTPError, ValueError) as exc:
                status, detail = 'failed', f'{type(exc).__name__}: {str(exc)[:200]}'
            took = (datetime.now(timezone.utc) - started).total_seconds()
            attempts = (entry.get('attempts', 0) + 1) if same and status == 'failed' else (1 if status == 'failed' else 0)
            if status == 'failed':
                log.warning('%s %s (%s): %s failed in %.1f s (attempt %d of %d). %s', kind, number, display, rule.label, took,
                            attempts, MAX_ATTEMPTS, detail)
                if attempts >= MAX_ATTEMPTS:
                    log.warning('%s %s: %s gave up after %d attempts; it runs again when the record is edited in Windchill.',
                                kind, number, rule.label, attempts)
            elif status != entry.get('status') or not same:
                log.info('%s %s (%s): %s -> %s in %.1f s. %s', kind, number, display, rule.label, status, took, detail)
            entry.update(agent=rule.agent, agent_label=rule.label, output=rule.output, modified=modified,
                         status=status, detail=detail, checked_at=now(), attempts=attempts,
                         fingerprint_version=FINGERPRINT_VERSION, agent_version=AGENT_VERSIONS.get(rule.agent, 1))
            process[key] = entry
            counts[status] = counts.get(status, 0) + 1
            _save(settings, state)   # a run can take minutes: keep its result even if the poller stops mid-cycle
        for key in [k for k in state.get('process_requests') or {} if k.startswith(f'{kind}:')]:
            request = state['process_requests'].pop(key)
            log.warning('%s: the request by %s was not carried out; Windchill does not list this record.', key, request['by'])
    return counts
