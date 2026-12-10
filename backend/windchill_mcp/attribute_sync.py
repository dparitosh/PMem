"""Writes EIF agent results back to the Windchill CAPA and change attributes the Windchill team defined.

| Object | State          | Agent    | Attributes                                                  | EIF_STATUS when complete |
|--------|----------------|----------|-------------------------------------------------------------|--------------------------|
| CAPA   | Investigation  | RCA      | EIF_INV_SUMMAY (spelled so in Windchill), EIF_RCA           | WINDCHILL_EIF_RCA_STATUS (COMPLETED_RCA) |
| CAPA   | Implementation | Solution | EIF_SOLU_OPTIONS, EIF_RECOMM_OPTION                         | WINDCHILL_EIF_SOLUTION_STATUS (COMPLETED_RCA) |
| Change | Open           | Impact   | EIF_IMPACT_SUMMARY                                          | COMPLETED_IMPACT         |

Every write also sets EIF_STATUS and EIF_SOURCE_ID. Runs only when WINDCHILL_ATTRIBUTE_WRITE_ENABLED=true.
Agentic orchestration: an accepted agent result is written at once, approved under the Windchill object's owner
(CreatedBy); a reviewer's own confirmation in EIF takes precedence when there is one. Impact waits for the Change
Control outcome. Until a result exists the record shows PENDING; an agent that could not produce one shows FAILED.
When a COMPLETED result is followed by PENDING or FAILED, its text attributes are cleared. Each value set is written once (digest in the process entry); a refused write is tried at most MAX_ATTEMPTS times
per value set. Windchill rules (checked live 2026-12-10): EIF_STATUS is an enumeration, text holds 500 characters,
a change request is written only while reserved and with its subtype.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from typing import Any

import httpx

from . import client, contract

log = logging.getLogger('eif.windchill_attributes')

MAX_TEXT = 500  # Windchill limit for every EIF text attribute (checked live 2026-12-10)
MORE = ' ... (full report in EIF)'
AGENTS = ('rca', 'solution', 'impact')
TEXT = {'rca': ('EIF_INV_SUMMAY', 'EIF_RCA'), 'solution': ('EIF_SOLU_OPTIONS', 'EIF_RECOMM_OPTION'),
        'impact': ('EIF_IMPACT_SUMMARY',)}
MAX_ATTEMPTS = 3   # same limit as the orchestrator's agent retries


def clip(text: str) -> str:
    text = str(text or '').strip()
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT - len(MORE)].rstrip() + MORE


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def _cause(analysis: dict, cause_id: Any) -> str | None:
    c = next((c for c in analysis.get('causes') or [] if c.get('id') == cause_id), None)
    return f"{c['id']}: {c.get('statement')}" if c else None


def rca_attributes(number: str, found: dict | None, failed: bool, approver: str = '',
                   done_status: str = 'COMPLETED_RCA') -> dict[str, str]:
    if failed or (found and not found.get('accepted')):
        return {'EIF_STATUS': 'FAILED', 'EIF_SOURCE_ID': f'EIF-RCA:CAPA:{number}'}
    confirmation = (found or {}).get('confirmation')
    if found and not confirmation and approver:
        # Agentic orchestration: the accepted draft stands as the finding, under the configured approver.
        a = found.get('analysis') or {}
        confirmation = {'occurrence_cause': _cause(a, a.get('occurrence_cause')),
                        'escape_point': _cause(a, a.get('escape_point')) or 'not shown by the evidence',
                        'confirmed_by': approver, 'confirmed_at': found.get('created_at')}
    if not found or not confirmation:
        return {'EIF_STATUS': 'PENDING', 'EIF_SOURCE_ID': f'EIF-RCA:CAPA:{number}'}
    analysis = found.get('analysis') or {}
    lines = [f"Problem: {(analysis.get('problem_statement') or {}).get('text', '')}"]
    for c in analysis.get('causes') or []:
        lines.append(f"{c.get('id')} [{c.get('category')}, {c.get('status')}]: {c.get('statement')}")
    lines.append(f"Evidence items: {len(found.get('evidence') or [])}.")
    rca = [f"Occurrence cause: {confirmation.get('occurrence_cause') or 'not confirmed'}",
           f"Escape point: {confirmation.get('escape_point') or 'not confirmed'}",
           f"Confirmed by {confirmation.get('confirmed_by')} on {str(confirmation.get('confirmed_at'))[:10]}."]
    return {'EIF_STATUS': done_status, 'EIF_SOURCE_ID': f"EIF-RCA:CAPA:{number}:{str(found.get('analysis_digest'))[:12]}",
            'EIF_INV_SUMMAY': clip(chr(10).join(lines)), 'EIF_RCA': clip(chr(10).join(rca))}


def solution_attributes(number: str, found: dict | None, failed: bool, done_status: str, approver: str = '') -> dict[str, str]:
    if failed or (found and not found.get('accepted')):
        return {'EIF_STATUS': 'FAILED', 'EIF_SOURCE_ID': f'EIF-SOL:CAPA:{number}'}
    selection = (found or {}).get('selection')
    if found and not selection and approver:
        # Agentic orchestration: the recommended options are selected under the configured approver.
        selection = {'options': ((found.get('solution') or {}).get('recommendation') or {}).get('options') or [],
                     'selected_by': approver, 'selected_at': found.get('created_at')}
    if not found or not selection:
        return {'EIF_STATUS': 'PENDING', 'EIF_SOURCE_ID': f'EIF-SOL:CAPA:{number}'}
    solution = found.get('solution') or {}
    options = [f"{o.get('id')} [{o.get('action_type')}] {o.get('title')} (addresses {', '.join(o.get('addresses') or [])})"
               for o in solution.get('options') or []]
    rec = solution.get('recommendation') or {}
    recomm = [f"Selected: {', '.join(selection.get('options') or [])} by {selection.get('selected_by')} on "
              f"{str(selection.get('selected_at'))[:10]}.",
              f"EIF recommended: {', '.join(rec.get('options') or [])}. {rec.get('rationale') or ''}".strip()]
    return {'EIF_STATUS': done_status, 'EIF_SOURCE_ID': f"EIF-SOL:CAPA:{number}:{str(found.get('solution_digest'))[:12]}",
            'EIF_SOLU_OPTIONS': clip(chr(10).join(options)), 'EIF_RECOMM_OPTION': clip(chr(10).join(recomm))}


def impact_attributes(number: str, item: dict | None, outcome: dict | None) -> dict[str, str]:
    if not item or item.get('stage') not in ('outcome_written', 'attached') or not outcome:
        return {'EIF_STATUS': 'PENDING', 'EIF_SOURCE_ID': f"EIF-CR:{(item or {}).get('tracking_id') or number}"}
    eif, decision = outcome.get('eif') or {}, outcome.get('decision') or {}
    lines = [f"Disposition: {decision.get('disposition')}", f"Rationale: {decision.get('rationale')}",
             f"Next action: {decision.get('next_action')}",
             f"EIF change request {eif.get('change_request_number')}, change order {eif.get('change_order_number')}.",
             'Approved: ' + '; '.join(f"{a.get('action')} by {a.get('by')}" for a in outcome.get('approvals') or [])]
    return {'EIF_STATUS': 'COMPLETED_IMPACT', 'EIF_SOURCE_ID': str(eif.get('change_request_number') or item.get('tracking_id')),
            'EIF_IMPACT_SUMMARY': clip(chr(10).join(lines))}


async def _stored(settings: Any, path: str, transport) -> dict | None:
    async with httpx.AsyncClient(timeout=60, transport=transport) as http:
        response = await http.get(f"{settings.agentic_base.rstrip('/')}/api/v1/change-intelligence/{path}",
                                  headers={'Authorization': f'Bearer {settings.read_token}'})
    if response.status_code == 404:
        return None
    response.raise_for_status()
    return response.json()


def _outcome(settings: Any, item: dict | None) -> dict | None:
    name = (item or {}).get('outcome_file')
    if not name or not settings.outbox_dir or '/' in name or chr(92) in name:
        return None
    try:
        return json.loads((settings.outbox_dir / name).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


async def values_for(entry: dict, settings: Any, state: dict, transport=None) -> dict[str, str]:
    number, agent = entry['number'], entry['agent']
    failed = entry.get('status') == 'failed' and entry.get('attempts', 0) >= MAX_ATTEMPTS
    if agent == 'rca':
        return rca_attributes(number, await _stored(settings, f'rca/CAPA/{number}', transport), failed, entry.get('owner') or '',
                              settings.eif_rca_status)
    if agent == 'solution':
        return solution_attributes(number, await _stored(settings, f'solution/CAPA/{number}', transport), failed,
                                   settings.eif_solution_status, entry.get('owner') or '')
    item = state.get('changes', {}).get(number)
    return impact_attributes(number, item, _outcome(settings, item))


async def writeback(settings: Any, state: dict, headers: dict[str, str], transport: httpx.AsyncBaseTransport | None = None,
                    agent_transport: httpx.AsyncBaseTransport | None = None) -> dict[str, int]:
    """Writes changed EIF attribute values for every CAPA and change an agent handles. Returns counts."""
    counts: dict[str, int] = {}
    for key, entry in (state.get('process') or {}).items():
        if entry.get('agent') not in AGENTS or not entry.get('oid') or entry.get('status') == 'not_available':
            continue
        try:
            values = await values_for(entry, settings, state, agent_transport)
        except (httpx.HTTPError, ValueError) as exc:
            log.warning('EIF result for %s could not be read: %s', key, type(exc).__name__)
            counts['unreadable'] = counts.get('unreadable', 0) + 1
            continue
        if str((entry.get('eif_attributes') or {}).get('status') or '').startswith('COMPLETED') and \
                not values['EIF_STATUS'].startswith('COMPLETED'):
            # The result no longer stands (failed or re-running): its earlier text must not stay beside the new status.
            values = {**values, **{name: None for name in TEXT[entry['agent']]}}
        digest = _digest([entry['agent'], values])
        if (entry.get('eif_attributes') or {}).get('digest') == digest:
            counts['unchanged'] = counts.get('unchanged', 0) + 1
            continue
        failures = entry.get('eif_attribute_failures') or {}
        if failures.get('digest') == digest and failures.get('count', 0) >= MAX_ATTEMPTS:
            counts['gave_up'] = counts.get('gave_up', 0) + 1   # waits for new values (a new agent result)
            continue
        try:
            result = await _write(settings, entry, values, headers, transport)
            problem = _error(result) if result.get('isError') else ''
        except (contract.ContractError, client.WindchillMCPError) as exc:
            problem = str(exc)[:300]
        if problem:
            log.warning('EIF attributes not written to %s: %s', key, problem)
            count = failures.get('count', 0) + 1 if failures.get('digest') == digest else 1
            entry['eif_attribute_failures'] = {'digest': digest, 'count': count, 'error': problem}
            counts['failed'] = counts.get('failed', 0) + 1
            continue
        entry.pop('eif_attribute_failures', None)
        # Our write changes LastModified: kept, so the poller and orchestrator do not take it for a user's edit.
        modified = await _modified_after(settings, entry, headers, transport)
        if modified:
            state.setdefault('eif_writes', {})[key] = modified
        entry['eif_attributes'] = {'digest': digest, 'status': values['EIF_STATUS'], 'written_at': _now()}
        log.info('EIF attributes written to %s: EIF_STATUS=%s.', key, values['EIF_STATUS'])
        counts['written'] = counts.get('written', 0) + 1
    return counts


async def _write(settings: Any, entry: dict, values: dict, headers: dict, transport) -> dict:
    tool, args = contract.eif_attributes_update(entry['kind'], entry['oid'], values,
                                                entry.get('odata_type', '') if entry['kind'] == 'CR' else '')
    if entry['kind'] != 'CR':
        return await client.call_tool(settings.mcp_url, tool, args, headers, transport=transport)
    # A change is updated only while reserved: reserve, write, and always release it again.
    reserved = await client.call_tool(settings.mcp_url, *contract.change_reservation(entry['oid'], True), headers, transport=transport)
    if reserved.get('isError'):
        return reserved
    try:
        return await client.call_tool(settings.mcp_url, tool, args, headers, transport=transport)
    finally:
        try:
            released = await client.call_tool(settings.mcp_url, *contract.change_reservation(entry['oid'], False), headers,
                                              transport=transport)
            problem = _error(released) if released.get('isError') else ''
        except client.WindchillMCPError as exc:
            problem = str(exc)[:300]
        if problem:  # the write's own result is kept; the open reservation is reported for a person to release
            log.error('Change %s is still reserved after the EIF write: %s', entry.get('number'), problem)


async def _modified_after(settings: Any, entry: dict, headers: dict, transport) -> str:
    """LastModified after EIF's write (and release), read back from Windchill."""
    tool, args = contract.last_modified(entry['kind'], entry['number'])
    try:
        row = await client.call_tool(settings.mcp_url, tool, args, headers, transport=transport)
        data = row.get('structuredContent') or json.loads(row['content'][0]['text'])
        rows = data.get('value') or data.get('rows') or []
        return str((rows[0] if rows else {}).get('LastModified') or '')
    except (client.WindchillMCPError, KeyError, IndexError, ValueError, TypeError) as exc:
        log.warning('LastModified of %s could not be read after the EIF write: %s', entry.get('number'), type(exc).__name__)
        return ''


def _error(result: dict) -> str:
    return ' '.join(str(c.get('text') or '') for c in result.get('content') or [] if isinstance(c, dict))[:300]


def _now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
