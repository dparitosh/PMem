"""Writes EIF agent results back to the Windchill CAPA and change attributes the Windchill team defined.

| Object | State          | Agent    | Attributes                                                  | EIF_STATUS when complete |
|--------|----------------|----------|-------------------------------------------------------------|--------------------------|
| CAPA   | Investigation  | RCA      | EIF_INV_SUMMAY (spelled so in Windchill), EIF_RCA           | COMPLETED_INVESTIGATION  |
| CAPA   | Plan           | Solution | EIF_SOLU_OPTIONS, EIF_RECOMM_OPTION                         | COMPLETED_IMPLEMENTATION |
| Change | Open           | Impact   | EIF_IMPACT_SUMMARY                                          | COMPLETED_IMPACT         |

Every write also sets EIF_STATUS and EIF_SOURCE_ID. Windchill sequence (Windchill team, 2026-12-10): outcome
attributes, then the report attachment (RCA or solution PDF on the CAPA, outcome PDF on the change), then COMPLETED_*. Runs only when WINDCHILL_ATTRIBUTE_WRITE_ENABLED=true.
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
import re
from datetime import datetime, timezone
from typing import Any, Callable

import httpx

from . import client, contract

log = logging.getLogger('eif.windchill_attributes')

MAX_TEXT = 500  # Windchill limit for every EIF text attribute (checked live 2026-12-10), counted here in UTF-8 bytes
MORE = ' ... (full report in EIF)'
AGENTS = ('rca', 'solution', 'impact')
TEXT = {'rca': ('EIF_INV_SUMMAY', 'EIF_RCA'), 'solution': ('EIF_SOLU_OPTIONS', 'EIF_RECOMM_OPTION'),
        'impact': ('EIF_IMPACT_SUMMARY',)}
from .orchestrator import MAX_ATTEMPTS  # noqa: E402 - same limit as the orchestrator's agent retries (WINDCHILL_AGENT_MAX_ATTEMPTS)


def clip(text: str) -> str:
    """At most MAX_TEXT UTF-8 bytes (safe whether Windchill counts characters or bytes), cut on a character."""
    text = str(text or '').strip()
    if len(text.encode('utf-8')) <= MAX_TEXT:
        return text
    room = MAX_TEXT - len(MORE.encode('utf-8'))
    return text.encode('utf-8')[:room].decode('utf-8', 'ignore').rstrip() + MORE


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def _cause(analysis: dict, cause_id: Any) -> str | None:
    c = next((c for c in analysis.get('causes') or [] if c.get('id') == cause_id), None)
    return f"{c['id']}: {c.get('statement')}" if c else None


def rca_confirmation(found: dict | None, approver: str) -> dict | None:
    """A reviewer's confirmation, or (agentic orchestration) the accepted draft, marked as a draft: it is released to
    Windchill under the object's owner, but nobody has confirmed it."""
    if not found or not found.get('accepted'):
        return None
    if found.get('confirmation') or not approver:
        return found.get('confirmation')
    a = found.get('analysis') or {}
    return {'occurrence_cause': _cause(a, a.get('occurrence_cause')),
            'escape_point': _cause(a, a.get('escape_point')) or 'not shown by the evidence',
            'draft': True, 'owner': approver, 'created_at': found.get('created_at')}


def solution_selection(found: dict | None, approver: str) -> dict | None:
    """A reviewer's selection, or (agentic orchestration) the agent's recommended options, marked as a draft."""
    if not found or not found.get('accepted'):
        return None
    if found.get('selection') or not approver:
        return found.get('selection')
    return {'options': ((found.get('solution') or {}).get('recommendation') or {}).get('options') or [],
            'draft': True, 'owner': approver, 'created_at': found.get('created_at')}


def rca_review(confirmation: dict, former: bool = False) -> str:
    """Who stands behind the root cause. former: the wording used before 2026-12-13, which named the owner of an
    unconfirmed draft as its reviewer; kept only to recognise results already sent with it."""
    if not confirmation.get('draft'):
        return f"Confirmed by {confirmation.get('confirmed_by')} on {str(confirmation.get('confirmed_at'))[:10]}."
    day = str(confirmation.get('created_at'))[:10]
    if former:
        return f"Confirmed by {confirmation['owner']} on {day}."
    owner = confirmation.get('owner')
    return f'Drafted by the EIF agent on {day}. ' + (f'Assigned reviewer: {owner} (Windchill owner); not yet confirmed.' if owner else 'Not yet confirmed by a reviewer.')


def solution_review(selection: dict, former: bool = False) -> str:
    """Who chose the options; former as in rca_review."""
    options = ', '.join(selection.get('options') or [])
    if not selection.get('draft'):
        return f"Selected: {options} by {selection.get('selected_by')} on {str(selection.get('selected_at'))[:10]}."
    day = str(selection.get('created_at'))[:10]
    if former:
        return f"Selected: {options} by {selection['owner']} on {day}."
    owner = selection.get('owner')
    return f'Proposed by the EIF agent on {day}: {options}. ' + (f'Assigned reviewer: {owner} (Windchill owner); not yet selected.' if owner else 'Not yet selected by a reviewer.')


FORMER_REVIEW = {'EIF_RCA': ('rca', 'confirmation', re.compile(r'^Confirmed by .+ on (\d{4}-\d\d-\d\d)\.$', re.M)),
                 'EIF_RECOMM_OPTION': ('solution', 'selection', re.compile(r'^Selected: (?P<options>.+?) by .+ on (\d{4}-\d\d-\d\d)\.', re.M))}


def current_review(field: str, text: str, found: dict | None) -> str:
    """Windchill text as EIF may repeat it. Results sent before 2026-12-13 name the record's owner as the reviewer of an
    unreviewed draft; that sentence is replaced when EIF holds this result (same day) without a review. Text that does
    not match, or whose result EIF does not hold, is returned as it is."""
    _agent, review, pattern = FORMER_REVIEW[field]
    match = pattern.search(text or '')
    if not match or not found or not found.get('accepted') or found.get(review):
        return text
    day = match.groups()[-1]
    if day != str(found.get('created_at'))[:10]:
        return text
    draft = {'draft': True, 'created_at': day, 'options': [match['options']] if review == 'selection' else []}
    return text[:match.start()] + (rca_review(draft) if review == 'confirmation' else solution_review(draft)) + text[match.end():]


async def with_current_review(row: dict, number: str, stored: Any) -> dict:
    """The CAPA row with its review sentences corrected; stored reads 'rca/CAPA/<n>' or 'solution/CAPA/<n>' from EIF."""
    changed = {}
    for field, (agent, _review, pattern) in FORMER_REVIEW.items():
        text = row.get(field)
        if isinstance(text, str) and pattern.search(text):
            changed[field] = current_review(field, text, await stored(f'{agent}/CAPA/{number}'))
    return {**row, **changed}


def rca_attributes(number: str, found: dict | None, failed: bool, approver: str = '',
                   done_status: str = 'COMPLETED_INVESTIGATION', former: bool = False) -> dict[str, str]:
    if failed or (found and not found.get('accepted')):
        return {'EIF_STATUS': 'FAILED', 'EIF_SOURCE_ID': f'EIF-RCA:CAPA:{number}'}
    confirmation = rca_confirmation(found, approver)
    if not found or not confirmation:
        return {'EIF_STATUS': 'PENDING', 'EIF_SOURCE_ID': f'EIF-RCA:CAPA:{number}'}
    analysis = found.get('analysis') or {}
    lines = [f"Problem: {(analysis.get('problem_statement') or {}).get('text', '')}"]
    for c in analysis.get('causes') or []:
        lines.append(f"{c.get('id')} [{c.get('category')}, {c.get('status')}]: {c.get('statement')}")
    lines.append(f"Evidence items: {len(found.get('evidence') or [])}.")
    rca = [f"Occurrence cause: {confirmation.get('occurrence_cause') or 'not confirmed'}",
           f"Escape point: {confirmation.get('escape_point') or 'not confirmed'}"]
    review = rca_review(confirmation, former)
    rca = [*rca, review] if former else [review, *rca]   # first, so the length limit never cuts it off
    return {'EIF_STATUS': done_status, 'EIF_SOURCE_ID': f"EIF-RCA:CAPA:{number}:{str(found.get('analysis_digest'))[:12]}",
            'EIF_INV_SUMMAY': clip(chr(10).join(lines)), 'EIF_RCA': clip(chr(10).join(rca))}


def solution_attributes(number: str, found: dict | None, failed: bool, done_status: str, approver: str = '',
                        former: bool = False) -> dict[str, str]:
    if failed or (found and not found.get('accepted')):
        return {'EIF_STATUS': 'FAILED', 'EIF_SOURCE_ID': f'EIF-SOL:CAPA:{number}'}
    selection = solution_selection(found, approver)
    if not found or not selection:
        return {'EIF_STATUS': 'PENDING', 'EIF_SOURCE_ID': f'EIF-SOL:CAPA:{number}'}
    solution = found.get('solution') or {}
    options = [f"{o.get('id')} [{o.get('action_type')}] {o.get('title')} (addresses {', '.join(o.get('addresses') or [])})"
               for o in solution.get('options') or []]
    rec = solution.get('recommendation') or {}
    recomm = [solution_review(selection, former),
              f"EIF recommended: {', '.join(rec.get('options') or [])}. {rec.get('rationale') or ''}".strip()]
    return {'EIF_STATUS': done_status, 'EIF_SOURCE_ID': f"EIF-SOL:CAPA:{number}:{str(found.get('solution_digest'))[:12]}",
            'EIF_SOLU_OPTIONS': clip(chr(10).join(options)), 'EIF_RECOMM_OPTION': clip(chr(10).join(recomm))}


def impact_attributes(number: str, item: dict | None, outcome: dict | None, done_status: str = 'COMPLETED_IMPACT') -> dict[str, str]:
    if not item or item.get('stage') not in ('outcome_written', 'attached') or not outcome:
        return {'EIF_STATUS': 'PENDING', 'EIF_SOURCE_ID': f"EIF-IMPACT:{(item or {}).get('tracking_id') or number}"}
    eif, decision = outcome.get('eif') or {}, outcome.get('decision') or {}
    lines = [f"Disposition: {decision.get('disposition')}", f"Rationale: {decision.get('rationale')}",
             f"Next action: {decision.get('next_action')}",
             f"EIF change request {eif.get('change_request_number')}, change order {eif.get('change_order_number')}.",
             'Approved: ' + '; '.join(f"{a.get('action')} by {a.get('by')}{' (automatic)' if a.get('automatic') else ''}" for a in outcome.get('approvals') or [])]
    if (outcome.get('linked_quality') or {}).get('capas') and decision.get('checked_reason'):
        from . import linked_quality
        lines = linked_quality.summary_lines(outcome)
    elif outcome.get('disposition_analysis'):
        analysis = outcome['disposition_analysis']
        lines[0] = f"Disposition: {analysis['disposition']} ({analysis['met']} of {analysis['total']} checks met, see report)"
    # 'EIF-' prefix: the change event reader knows this is EIF's own value, not an investigation case link.
    return {'EIF_STATUS': done_status, 'EIF_SOURCE_ID': f"EIF-IMPACT:{eif.get('change_request_number') or item.get('tracking_id')}",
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


Attachment = Callable[[], tuple[str, bytes]]   # built only when it is about to be sent


async def values_for(entry: dict, settings: Any, state: dict, transport=None) -> tuple[dict[str, str], Attachment | None, dict[str, str] | None]:
    """Attribute values, the report to attach before a COMPLETED status (None while PENDING or FAILED), and the values
    in the former wording when that differs."""
    from . import capa_reports
    number, agent, owner = entry['number'], entry['agent'], entry.get('owner') or ''
    failed = entry.get('status') == 'failed' and entry.get('attempts', 0) >= MAX_ATTEMPTS
    if agent == 'rca':
        found = await _stored(settings, f'rca/CAPA/{number}', transport)
        values = rca_attributes(number, found, failed, owner, settings.eif_rca_status)
        former = rca_attributes(number, found, failed, owner, settings.eif_rca_status, former=True)
        return values, (lambda: capa_reports.rca_report(number, found, rca_confirmation(found, owner))), former
    if agent == 'solution':
        found = await _stored(settings, f'solution/CAPA/{number}', transport)
        values = solution_attributes(number, found, failed, settings.eif_solution_status, owner)
        former = solution_attributes(number, found, failed, settings.eif_solution_status, owner, former=True)
        return values, (lambda: capa_reports.solution_report(number, found, solution_selection(found, owner))), former
    item = state.get('changes', {}).get(number)
    if failed and not item:
        return {'EIF_STATUS': 'FAILED', 'EIF_SOURCE_ID': f'EIF-IMPACT:{number}'}, None, None
    return impact_attributes(number, item, _outcome(settings, item), settings.eif_impact_status), (lambda: _outcome_pdf(settings, item)), None


def _outcome_pdf(settings: Any, item: dict) -> tuple[str, bytes]:
    """The change outcome PDF the poller wrote to the outbox; rendered from the outcome JSON when it is missing."""
    name = str(item.get('outcome_file') or '')[:-5] + '.pdf'
    path = settings.outbox_dir / name
    if not path.is_file():
        from . import outcome_files, outcome_pdf
        path.write_bytes(outcome_pdf.render(_outcome(settings, item) or {}, str(item.get('outcome_sha256') or ''),
                                            outcome_files.revision_of(path.stem)))
    return name, path.read_bytes()


async def writeback(settings: Any, state: dict, headers: dict[str, str], transport: httpx.AsyncBaseTransport | None = None,
                    agent_transport: httpx.AsyncBaseTransport | None = None, attach: bool = True) -> dict[str, int]:
    """Writes changed EIF attribute values for every CAPA and change an agent handles. Returns counts. Without
    `attach` (WINDCHILL_ATTACH_ENABLED=false) the attributes are written but no report is attached, so a result stays
    PENDING: the Windchill sequence sets COMPLETED only after the attachment."""
    counts: dict[str, int] = {}
    for key, entry in (state.get('process') or {}).items():
        if entry.get('agent') not in AGENTS or not entry.get('oid') or entry.get('status') == 'not_available':
            continue
        try:
            await _one(settings, state, key, entry, headers, transport, agent_transport, attach, counts)
        except Exception as exc:  # noqa: BLE001 - one record must not stop the others
            log.exception('EIF write-back for %s failed: %s', key, type(exc).__name__)
            counts['error'] = counts.get('error', 0) + 1
    return counts


def _review_kept(text: str) -> str:
    """The corrected text within the length limit; when it must be cut, the review sentence goes first so it stays."""
    if len(text.encode('utf-8')) <= MAX_TEXT:
        return text
    lines = text.splitlines()
    return clip(chr(10).join(sorted(lines, key=lambda line: 'by the EIF agent on' not in line)))


async def correct_former_reviews(settings: Any, state: dict, headers: dict[str, str], transport: httpx.AsyncBaseTransport | None = None,
                                 agent_transport: httpx.AsyncBaseTransport | None = None) -> dict[str, int]:
    """Replaces, once per CAPA, the sentence that named the record's owner as the reviewer of an unreviewed draft. Only that
    sentence in EIF_RCA and EIF_RECOMM_OPTION changes: status, source id, reports and agent runs stay. The earlier text is
    kept in the entry. A CAPA whose result EIF does not hold, or that a person reviewed, is left as it is."""
    from . import event_sync
    counts: dict[str, int] = {}
    for key, entry in (state.get('process') or {}).items():
        if entry.get('kind') != 'CAPA' or not entry.get('oid') or not entry.get('eif_attributes') or entry.get('review_text') \
                or entry.get('eif_progress') or entry.get('review_text_failures', 0) >= MAX_ATTEMPTS:
            continue
        number, problem = entry['number'], ''
        try:
            rows = await event_sync.read_all(settings.mcp_url, contract.TOOL_QUERY, {
                'domain': 'CAPA', 'entity_set': 'CAPAs', 'filter': f"Number eq '{number}'"}, headers, transport)
            row = rows[0] if rows else {}
            if row.get('ID') != entry['oid']:
                continue   # deleted or replaced in Windchill: the orchestrator handles that
            new = await with_current_review(row, number, lambda path: _stored(settings, path, agent_transport))
            changed = {f: _review_kept(new[f]) for f in FORMER_REVIEW if new.get(f) != row.get(f)}
            if changed:
                status = row.get('EIF_STATUS')
                status = status.get('Value') if isinstance(status, dict) else status
                result = await _write(settings, entry, {'EIF_STATUS': status, **changed}, headers, transport)
                problem = _error(result) or 'refused without a reason' if result.get('isError') else ''
        except (contract.ContractError, client.WindchillMCPError, event_sync.MappingError, httpx.HTTPError, ValueError) as exc:
            problem = f'{type(exc).__name__}: {str(exc)[:250]}'
        if problem:
            log.warning('Review sentence of %s not corrected: %s', key, problem)
            if 'not reachable' not in problem and 'HTTP 5' not in problem:   # an outage does not use up the tries
                entry['review_text_failures'] = entry.get('review_text_failures', 0) + 1
            counts['failed'] = counts.get('failed', 0) + 1
            continue
        entry.pop('review_text_failures', None)
        entry['review_text'] = {'checked_at': _now(), 'former': {f: row[f] for f in changed}}
        if changed:
            modified = await _modified_after(settings, entry, headers, transport)
            if modified:
                state.setdefault('eif_writes', {})[key] = modified
            log.info('Review sentence of %s corrected in %s.', key, ', '.join(changed))
        outcome = 'corrected' if changed else 'already_right'
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts


def _already_sent(entry: dict, values: dict, attach: bool) -> bool:
    """Whether these values are in Windchill, complete for the current settings (the report too when attachments are on)."""
    if values['EIF_STATUS'].startswith('COMPLETED'):
        if not attach:
            values = {**values, 'EIF_STATUS': 'PENDING'}
        elif not entry.get('eif_attached'):
            return False
    return (entry.get('eif_attributes') or {}).get('digest') == _digest([entry['agent'], values])


async def _one(settings: Any, state: dict, key: str, entry: dict, headers: dict, transport, agent_transport,
               attach: bool, counts: dict[str, int]) -> None:
    if entry.get('eif_reset') and entry.get('status') == 'failed' and entry.get('attempts', 0) < MAX_ATTEMPTS:
        counts['rerun_pending'] = counts.get('rerun_pending', 0) + 1
        return   # the requested run is tried again: do not put the earlier result back meanwhile
    try:
        values, attachment, former = await values_for(entry, settings, state, agent_transport)
    except (httpx.HTTPError, ValueError) as exc:
        log.warning('EIF result for %s could not be read: %s', key, type(exc).__name__)
        counts['unreadable'] = counts.get('unreadable', 0) + 1
        return
    if str((entry.get('eif_attributes') or {}).get('status') or '').startswith('COMPLETED') and \
            not values['EIF_STATUS'].startswith('COMPLETED'):
        # The result no longer stands (failed or re-running): its earlier text must not stay beside the new status.
        values = {**values, **{name: None for name in TEXT[entry['agent']]}}
    digest = _digest([entry['agent'], values])
    if former and former != values and _already_sent(entry, former, attach):
        # The same result is already in Windchill in the former wording. It is not sent again for its wording;
        # correct_former_reviews replaces only the review sentence.
        counts['unchanged'] = counts.get('unchanged', 0) + 1
        return
    reported = entry.get('eif_attached') or entry['kind'] == 'CR' or not values['EIF_STATUS'].startswith('COMPLETED')
    if values['EIF_STATUS'].startswith('COMPLETED') and not attach:
        # Attachments are off: the outcome attributes are written, the status stays PENDING (Windchill sequence).
        values = {**values, 'EIF_STATUS': 'PENDING'}
        digest, reported = _digest([entry['agent'], values]), True
    if (entry.get('eif_attributes') or {}).get('digest') == digest and reported:
        counts['unchanged'] = counts.get('unchanged', 0) + 1
        return   # (a CAPA completed before reports were attached runs the sequence once more)
    failures = entry.get('eif_attribute_failures') or {}
    if failures.get('digest') == digest and failures.get('count', 0) >= MAX_ATTEMPTS:
        counts['gave_up'] = counts.get('gave_up', 0) + 1   # waits for new values (a new agent result)
        return
    problem = await _complete(settings, state, key, entry, values, attachment, digest, headers, transport)
    if problem:
        log.warning('EIF attributes not written to %s: %s', key, problem)
        count = failures.get('count', 0) + 1 if failures.get('digest') == digest else 1
        entry['eif_attribute_failures'] = {'digest': digest, 'count': count, 'error': problem}
        counts['failed'] = counts.get('failed', 0) + 1
        return
    entry.pop('eif_attribute_failures', None)
    entry.pop('eif_reset', None)
    entry['eif_attributes'] = {'digest': digest, 'status': values['EIF_STATUS'], 'written_at': _now()}
    log.info('EIF attributes written to %s: EIF_STATUS=%s.', key, values['EIF_STATUS'])
    counts['written'] = counts.get('written', 0) + 1


async def _complete(settings: Any, state: dict, key: str, entry: dict, values: dict, attachment: Attachment | None,
                    digest: str, headers: dict, transport) -> str:
    """Windchill sequence: the outcome attributes (status still PENDING), then the report attachment, then the
    COMPLETED status. PENDING and FAILED are one write. Progress is kept per value set, so a retry resumes.
    Returns an error text, or '' when done."""
    done = values['EIF_STATUS'].startswith('COMPLETED')
    progress = entry.get('eif_progress') if (entry.get('eif_progress') or {}).get('digest') == digest else {'digest': digest}
    entry['eif_progress'] = progress
    steps = [('attributes', {**values, 'EIF_STATUS': 'PENDING'} if done else values)]
    if done:
        steps += [('attachment', None), ('status', {'EIF_STATUS': values['EIF_STATUS'], 'EIF_SOURCE_ID': values['EIF_SOURCE_ID']})]
    for step, body in steps:
        if progress.get(step):
            continue
        try:
            if step == 'attachment':
                problem = await _attach(settings, state, entry, attachment, headers, transport)
            else:
                result = await _write(settings, entry, body, headers, transport)
                problem = _error(result) if result.get('isError') else ''
        except (contract.ContractError, client.WindchillMCPError, OSError, ValueError) as exc:
            problem = f'{type(exc).__name__}: {str(exc)[:250]}'
        if problem:
            return f'{step}: {problem}'
        progress[step] = _now()
        # Our write changes LastModified: kept, so the poller and orchestrator do not take it for a user's edit.
        modified = await _modified_after(settings, entry, headers, transport)
        if modified:
            state.setdefault('eif_writes', {})[key] = modified
    entry.pop('eif_progress', None)
    return ''


async def _attach(settings: Any, state: dict, entry: dict, attachment: Attachment | None, headers: dict, transport) -> str:
    """Attaches the report once (by file name) and confirms that Windchill lists it. A change outcome PDF the poller
    already attached is not sent again."""
    if attachment is None:
        return 'no report to attach'
    name, content = attachment()
    item = state.get('changes', {}).get(entry['number']) if entry['kind'] == 'CR' else None
    sent = set((item or {}).get('attached') or []) | set(entry.get('eif_attached') or [])
    if name in sent:
        return ''
    # An earlier try may have got through. A CAPA report's name carries its content id, and its PDF is made anew each time.
    if not await _listed(settings, entry, name, None if entry['kind'] == 'CAPA' else len(content), headers, transport):
        tool, args = contract.attach_file(entry['kind'], entry['number'], name, content)
        result = await client.call_tool(settings.mcp_url, tool, args, headers, transport=transport)
        if result.get('isError'):
            return _error(result)
        if await _listed(settings, entry, name, len(content), headers, transport) is False:
            return f'Windchill accepted {name} but does not list it.'
    entry['eif_attached'] = sorted({*(entry.get('eif_attached') or []), name})[-20:]
    if item is not None:
        item['attached'] = sorted({*(item.get('attached') or []), name})
    log.info('EIF report %s attached to %s %s.', name, entry['kind'], entry['number'])
    return ''


async def _listed(settings: Any, entry: dict, name: str, size: int | None, headers: dict, transport) -> bool | None:
    """Whether Windchill lists this file on the record; None when its list cannot be read (nothing is concluded)."""
    from . import event_sync, outcome_files
    try:
        found = await outcome_files.attachments(settings.mcp_url, [entry['number']], headers, transport, entry['kind'])
    except (client.WindchillMCPError, event_sync.MappingError, contract.ContractError, httpx.HTTPError, ValueError) as exc:
        log.warning('Attachments of %s %s could not be read (%s).', entry['kind'], entry['number'], type(exc).__name__)
        return None
    return outcome_files.holds(found.get(entry['number'], []), name, size)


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
