"""End-to-end acceptance check for the Windchill agents and orchestration. Read only by default.

    python -m backend.windchill_mcp.acceptance                 # check every hop, change nothing
    python -m backend.windchill_mcp.acceptance --run-agents    # also run each agent once on a record in its state
    python -m backend.windchill_mcp.acceptance --json report.json

Hops checked, each PASS / WARN / FAIL with the reason:
  settings      the poller's settings load and the Windchill credential is present
  windchill     the Windchill MCP answers a read (change requests, CAPAs)
  states        each agent's trigger states (WINDCHILL_STATES_*) occur in Windchill; a state never seen is a likely
                name mismatch with this customer's workflow
  poller        the poller process state is fresh (written within a few poll intervals)
  process       per agent: records done, waiting, failed, given up (after WINDCHILL_AGENT_MAX_ATTEMPTS)
  eif           the agentic API answers (process status, changes)
  llm           the configured language model answers
  lessons       the approved-lesson store can be read
  agents        (--run-agents) each agent runs on one record that is in its trigger state now

Nothing here is specific to one customer: record numbers come from Windchill, states and endpoints from settings.
Credentials are read from the environment and never printed. Windchill is never written: --run-agents asks EIF to
run an agent and stores its result in EIF only (attribute write-back stays with the poller and its switches).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx

PASS, WARN, FAIL = 'PASS', 'WARN', 'FAIL'
AGENT_PATHS = {  # agent -> (record kind, agentic API path for one record); RCA also runs on NC/PR, here on CAPA
    'rca': ('CAPA', '/api/v1/change-intelligence/rca/CAPA/{number}'),
    'solution': ('CAPA', '/api/v1/change-intelligence/solution/CAPA/{number}'),
    'impact': ('CR', '/api/v1/change-intelligence/changes/{number}/assessment'),
    'change_summary': ('CR', '/api/v1/change-intelligence/summary/CR/{number}'),
    'capa_summary': ('CAPA', '/api/v1/change-intelligence/summary/CAPA/{number}'),
}


class Report:
    def __init__(self):
        self.rows: list[dict[str, str]] = []

    def add(self, hop: str, outcome: str, detail: str) -> None:
        self.rows.append({'hop': hop, 'outcome': outcome, 'detail': ' '.join(str(detail).split())[:400]})

    @property
    def failed(self) -> bool:
        return any(r['outcome'] == FAIL for r in self.rows)

    def print(self) -> None:
        width = max((len(r['hop']) for r in self.rows), default=8)
        for r in self.rows:
            print(f"{r['outcome']:<4}  {r['hop']:<{width}}  {r['detail']}")
        counts = {k: sum(r['outcome'] == k for r in self.rows) for k in (PASS, WARN, FAIL)}
        print(f"\n{counts[PASS]} passed, {counts[WARN]} warnings, {counts[FAIL]} failed.")


def _state_of(row: dict[str, Any]) -> tuple[str, str]:
    value = row.get('State')
    if isinstance(value, dict):
        return str(value.get('Value') or ''), str(value.get('Display') or '')
    return str(value or ''), ''


def check_proposal_mode(report: Report) -> None:
    if os.getenv('OLLAMA_PROPOSAL_MODE', 'structured').strip().lower() == 'native':
        report.add('llm', WARN, 'OLLAMA_PROPOSAL_MODE=native needs a model with tool calling; models without it (for example '
                                'llama3) refuse every agent recommendation with HTTP 400. Use structured unless the model was verified.')


async def check_attachments(report: Report, settings, state: dict, headers: dict) -> None:
    """Does Windchill hold the outcome files EIF recorded as attached? Read only; nothing is sent again."""
    from . import outcome_files
    if not settings.attach_enabled or settings.attach_object_type != 'CR' or not settings.outbox_dir:
        return
    sent = {n: i['outcome_file'] for n, i in (state.get('changes') or {}).items() if i.get('stage') == 'attached' and i.get('outcome_file')}
    if not sent:
        return
    try:
        listed = await outcome_files.attachments(settings.mcp_url, list(sent), headers)
    except Exception as exc:  # noqa: BLE001 - reported
        report.add('attachments', WARN, f'Not checked: {type(exc).__name__}: {str(exc)[:200]}')
        return
    gone = sorted(n for n in sent if n not in listed)
    wrong = []
    for number, name in sent.items():
        files = [settings.outbox_dir / name, settings.outbox_dir / (name[:-5] + '.pdf')]
        if number in listed and not all(outcome_files.holds(listed[number], f.name, f.stat().st_size) for f in files if f.is_file()):
            wrong.append(number)
    good = len(sent) - len(gone) - len(wrong)
    report.add('attachments', WARN if wrong else PASS, f'{good} of {len(sent) - len(gone)} change(s) hold the current outcome files in Windchill.'
               + (f" Missing or older files: {', '.join(sorted(wrong))}." if wrong else ''))
    if gone:
        report.add('attachments', WARN, f"No longer in Windchill, so EIF cannot write to them: {', '.join(gone)}.")


async def check_capa_reports(report: Report, settings, state: dict, headers: dict) -> None:
    """Does Windchill still list every report EIF attached to a CAPA? Read only: a person may have removed one on purpose."""
    from . import outcome_files
    sent = {e['number']: e['eif_attached'] for e in (state.get('process') or {}).values()
            if e.get('kind') == 'CAPA' and e.get('number') and e.get('eif_attached')}
    if not sent:
        return
    try:
        listed = await outcome_files.attachments(settings.mcp_url, list(sent), headers, None, 'CAPA')
    except Exception as exc:  # noqa: BLE001 - reported
        report.add('capa_reports', WARN, f'Not checked: {type(exc).__name__}: {str(exc)[:200]}')
        return
    gone = sorted(n for n in sent if n not in listed)
    missing = {n: [f for f in files if not outcome_files.holds(listed[n], f)] for n, files in sorted(sent.items()) if n in listed}
    missing = {n: files for n, files in missing.items() if files}
    total = sum(len(files) for n, files in sent.items() if n in listed)
    lost = sum(len(files) for files in missing.values())
    report.add('capa_reports', WARN if lost else PASS, f'{total - lost} of {total} CAPA report(s) EIF attached are in Windchill.'
               + (' Missing: ' + '; '.join(f"{n}: {', '.join(files)}" for n, files in missing.items())
                  + '. They may have been removed in Windchill; EIF does not send them again.' if lost else ''))
    if gone:
        report.add('capa_reports', WARN, f"No longer in Windchill: {', '.join(gone)}.")



def settings_drift(health: dict, environ) -> list[str]:
    """Differences between the model settings the running EIF reports and those in .env.local.

    The services read .env.local only when they start; this check reads it now. A difference means EIF was not
    restarted after a change, or the file names a setting twice. Only names and switches are compared, never keys.
    """
    if not isinstance(health, dict) or not health.get('provider'):
        return []
    drift = []
    def wanted(name, default=''):
        return str(environ.get(name, default) or default).strip()
    provider = wanted('USE_LLM').lower()
    if provider and str(health['provider']).lower() != provider:
        drift.append(f"provider {health['provider']} is running, .env.local says USE_LLM={provider}")
        return drift
    if str(health['provider']).lower() != 'ollama':
        return drift
    model = wanted('LLM_MODEL_NAME')
    if model and health.get('model') and health['model'] != model:
        drift.append(f"model {health['model']} is running, .env.local says LLM_MODEL_NAME={model}")
    discovery = wanted('OLLAMA_DISCOVERY_ENABLED', 'true').lower()
    endpoint = str(health.get('endpoint') or '')
    running = False if health.get('discovery_enabled') is False else True if endpoint.endswith('/api/tags') else None
    if running is not None and discovery in ('true', 'false') and running != (discovery == 'true'):
        drift.append(f"model discovery is {'on' if running else 'off'}, .env.local says OLLAMA_DISCOVERY_ENABLED={discovery}")
    return drift


async def run(args, env=os.environ) -> Report:
    from . import contract, event_sync, orchestrator, poller
    report = Report()

    # settings
    try:
        settings = poller.Settings.from_env(env)
        token_provider = poller.build_token_provider(env)
    except (poller.SettingsError, KeyError, ValueError) as exc:
        report.add('settings', FAIL, f'{type(exc).__name__}: {exc}' if not isinstance(exc, KeyError) else f'Missing setting {exc}')
        return report
    if token_provider is None:
        report.add('settings', FAIL, 'No Windchill credential: set WINDCHILL_MCP_SERVICE_TOKEN, or WINDCHILL_MCP_AUTH=mcp-managed.')
        return report
    switches = {name: env.get(name, 'false') for name in ('WINDCHILL_MCP_ENABLED', 'WINDCHILL_ORCHESTRATOR_ENABLED',
                                                          'WINDCHILL_ATTRIBUTE_WRITE_ENABLED', 'WINDCHILL_ATTACH_ENABLED')}
    off = [k for k in ('WINDCHILL_MCP_ENABLED', 'WINDCHILL_ORCHESTRATOR_ENABLED') if switches[k] != 'true']
    report.add('settings', WARN if off else PASS, ('Off: ' + ', '.join(off) + '. ' if off else '') +
               'Write-back ' + ('on' if switches['WINDCHILL_ATTRIBUTE_WRITE_ENABLED'] == 'true' else 'off') +
               ', attachments ' + ('on' if switches['WINDCHILL_ATTACH_ENABLED'] == 'true' else 'off') + '.')

    # windchill and states
    headers = settings.mcp_headers(await token_provider())
    rows_by_kind: dict[str, list[dict]] = {}
    queries = {'CR': (contract.TOOL_QUERY, {'domain': 'ChangeMgmt', 'entity_set': 'ChangeRequests', 'select': 'Number,State',
                                            'orderby': 'LastModified desc', 'top': args.top}),
               'CAPA': (contract.TOOL_QUERY, {'domain': 'CAPA', 'entity_set': 'CAPAs', 'select': 'Number,State',
                                              'orderby': 'LastModified desc', 'top': args.top})}
    for kind, (tool, query) in queries.items():
        started = time.monotonic()
        try:
            rows_by_kind[kind] = await event_sync.read_all(settings.mcp_url, tool, query, headers, None)
            report.add('windchill', PASS, f'{kind}: {len(rows_by_kind[kind])} record(s) read in {time.monotonic() - started:.1f} s.')
        except Exception as exc:  # noqa: BLE001 - reported, never raised
            rows_by_kind[kind] = []
            report.add('windchill', FAIL, f'{kind} could not be read: {type(exc).__name__}: {str(exc)[:300]}')
    in_state: dict[str, list[str]] = {}
    for rule in orchestrator.RULES:
        if not rows_by_kind.get(rule.kind) and any(r['hop'] == 'windchill' and r['outcome'] == FAIL and r['detail'].startswith(rule.kind + ' ')
                                                   for r in report.rows):
            in_state[rule.agent] = []
            report.add(f'states:{rule.agent}', WARN, f'Not checked: {rule.kind} records could not be read from Windchill.')
            continue
        matches = [r.get('Number') for r in rows_by_kind.get(rule.kind, [])
                   if orchestrator.rule_for(rule.kind, *_state_of(r)) is rule and r.get('Number')]
        in_state[rule.agent] = matches
        seen = sorted({orchestrator._key(_state_of(r)[0]) for r in rows_by_kind.get(rule.kind, [])} - {''})
        report.add(f'states:{rule.agent}', PASS if matches else WARN,
                   f"{rule.kind} in {'/'.join(rule.states)}: {len(matches)}" + ('' if matches else
                   f". No {rule.kind} is in this state now; states seen: {', '.join(seen) or 'none'}. "
                   f"If the workflow names it differently set WINDCHILL_STATES_{rule.agent.upper()}."))

    # poller freshness and process outcomes
    state_path = settings.state_file
    if not state_path.is_file():
        report.add('poller', FAIL, f'No poller state at {state_path}: the poller has not run.')
        state = {}
    else:
        age = time.time() - state_path.stat().st_mtime
        limit = max(3 * settings.interval_seconds, 300)
        report.add('poller', PASS if age <= limit else FAIL,
                   f'State written {age:.0f} s ago (limit {limit:.0f} s).' + ('' if age <= limit else ' The poller is not running: Restart EIF.'))
        state = poller.load_state(state_path)
        health = state.get('health') or {}
        if health.get('error'):
            report.add('poller', FAIL, f"Polls failing since {health.get('failing_since')} ({health.get('failed_cycles')} cycle(s)); "
                       f"last success {health.get('last_success_at') or 'never'}: {health['error']}")
        elif health.get('last_success_at'):
            report.add('poller', PASS, f"Last successful poll {health['last_success_at']}.")
    process = state.get('process') or {}
    for rule in orchestrator.RULES:
        entries = [e for e in process.values() if e.get('agent') == rule.agent]
        counts: dict[str, int] = {}
        for e in entries:
            key = 'gave_up' if e.get('status') == 'failed' and e.get('attempts', 0) >= orchestrator.MAX_ATTEMPTS else e.get('status', '?')
            counts[key] = counts.get(key, 0) + 1
        stuck = [f"{e.get('number')}: {str(e.get('detail') or '')[:120]}" for e in entries
                 if e.get('status') == 'failed' and e.get('attempts', 0) >= orchestrator.MAX_ATTEMPTS]
        outcome = FAIL if stuck else PASS
        report.add(f'process:{rule.agent}', outcome, (', '.join(f'{k} {v}' for k, v in sorted(counts.items())) or 'no records yet')
                   + ('. Gave up: ' + '; '.join(stuck[:5]) if stuck else ''))

    await check_attachments(report, settings, state, headers)
    await check_capa_reports(report, settings, state, headers)

    # EIF services
    eif_headers = {'Authorization': f'Bearer {settings.read_token}'} if settings.read_token else {}
    base = settings.agentic_base.rstrip('/')
    async with httpx.AsyncClient(timeout=args.timeout, trust_env=False) as http:
        for path, label in (('/api/v1/change-intelligence/process/status', 'process status'),
                            ('/api/v1/change-intelligence/changes', 'changes')):
            try:
                response = await http.get(base + path, headers=eif_headers)
                report.add('eif', PASS if response.status_code == 200 else FAIL, f'{label}: HTTP {response.status_code}.')
            except httpx.HTTPError as exc:
                report.add('eif', FAIL, f'{label}: {type(exc).__name__} (is EIF running?).')
        try:
            response = await http.get(base + '/api/v1/llm/health', headers=eif_headers)
            body = response.json() if response.status_code == 200 else {}
            status = str(body.get('status') or '')
            ready = bool(body.get('ok') or body.get('ready') or status in ('ok', 'ready', 'available', 'generation_verified'))
            unverified = status == 'generation_unverified'
            endpoint = str(body.get('endpoint') or '')
            plain = endpoint.startswith('http://') and not endpoint.startswith(('http://127.', 'http://localhost'))
            drift = settings_drift(body, env)
            if drift:
                report.add('llm', FAIL, 'The running EIF does not use the settings in .env.local: ' + '; '.join(drift)
                           + '. Restart EIF so that the services read .env.local again.')
            report.add('llm', PASS if ready else WARN if unverified else FAIL,
                       f"{status or 'HTTP ' + str(response.status_code)}; provider {body.get('provider', '?')}, model {body.get('model', '?')}"
                       + ('. Generation is not probed by health; --run-agents shows whether the agents get answers.' if unverified else
                          '' if ready else '. Agents fall back to evidence only.'))
            if plain:
                report.add('llm', WARN, 'The model endpoint is plain http to a remote host: its API key travels unencrypted. '
                                        'Ask the gateway owner to offer https, then change the URL.')
        except (httpx.HTTPError, ValueError) as exc:
            report.add('llm', FAIL, f'Health could not be read: {type(exc).__name__}.')
        check_proposal_mode(report)

        # lessons
        try:
            from backend.agentic_service import summary_agent
            store = summary_agent.Store()
            report.add('lessons', PASS, f'{len(store.lessons.all())} part(s) with approved lessons; '
                       f'{len(store.reports.all())} summary report(s), approve them to keep lessons.')
        except Exception as exc:  # noqa: BLE001 - reported
            report.add('lessons', WARN, f'Lesson store could not be read: {type(exc).__name__}.')

        # agents
        if args.run_agents:
            for agent, (kind, path) in AGENT_PATHS.items():
                numbers = in_state.get(agent) or []
                if not numbers:
                    report.add(f'agent:{agent}', WARN, f'Not run: no {kind} is in its trigger state now.')
                    continue
                number = numbers[0]
                started = time.monotonic()
                method = 'GET' if agent == 'impact' else 'POST'
                try:
                    response = await http.request(method, base + path.format(number=number), headers=eif_headers,
                                                  json=None if method == 'GET' else {})
                    body = response.json() if response.headers.get('content-type', '').startswith('application/json') else {}
                    ok = response.status_code in (200, 201, 202)
                    note = body.get('problems') or body.get('detail') or body.get('status') or ''
                    report.add(f'agent:{agent}', PASS if ok else FAIL, f'{kind} {number}: HTTP {response.status_code} in '
                               f'{time.monotonic() - started:.0f} s' + (f'; {str(note)[:200]}' if note else '.'))
                except (httpx.HTTPError, ValueError) as exc:
                    report.add(f'agent:{agent}', FAIL, f'{kind} {number}: {type(exc).__name__} after {time.monotonic() - started:.0f} s.')
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='End-to-end acceptance check for the Windchill agents (read only by default).')
    parser.add_argument('--run-agents', action='store_true', help='also run each agent once on a record in its trigger state')
    parser.add_argument('--top', type=int, default=int(os.getenv('WINDCHILL_ACCEPTANCE_TOP', '200')), help='records read per type')
    parser.add_argument('--timeout', type=float, default=float(os.getenv('WINDCHILL_ACCEPTANCE_TIMEOUT', '600')), help='seconds per agent call')
    parser.add_argument('--json', type=Path, help='also write the report as JSON')
    args = parser.parse_args(argv)
    report = asyncio.run(run(args))
    report.print()
    if args.json:
        args.json.write_text(json.dumps({'rows': report.rows, 'failed': report.failed}, indent=1), encoding='utf-8')
    return 1 if report.failed else 0


if __name__ == '__main__':
    sys.exit(main())
