"""Runs the Windchill -> EIF change flow on an interval.

Each cycle:
1. Discover: change requests modified in Windchill since the last checkpoint (read-only wc_query), plus any
   numbers listed in the optional change number file (one per line, `#` starts a comment).
2. Record: read each change through the MCP server and post it to EIF as a PLM event.
3. Prepare: ask EIF to validate the event and open the governed EIF change request (Change Control approves it).
4. Decide: start the agent decision once EIF has the verified processing result (after that approval).
Progress is kept in a state file so a restart continues where it stopped. Run once with `--once`, or leave it running.

Configuration is read from environment variables. Values are never logged; only names of missing variables are.
"""
from __future__ import annotations

import argparse
import re
import asyncio
import ipaddress
import logging
import os
import json
import socket
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Awaitable, Callable, Mapping
from urllib.parse import urlparse

import httpx

from . import bom_sync, client, contract, event_sync
from backend.eif_platform.service_urls import is_own_service, own_service_url

log = logging.getLogger('eif.windchill_poller')

# Outcomes that need no retry: the event exists in EIF (or conflicts with an existing one).
DONE_OUTCOMES = {'accepted', 'idempotent', 'conflict'}
MIN_INTERVAL_SECONDS = 10.0


STATE_FILE_DEFAULT = 'data/windchill/poller-state.json'


def state_file(env=None) -> Path:
    """The poller state file: WINDCHILL_MCP_STATE_FILE, a relative path taken from the repository root."""
    value = (env if env is not None else os.environ).get('WINDCHILL_MCP_STATE_FILE', '').strip() or STATE_FILE_DEFAULT
    path = Path(value)
    return path if path.is_absolute() else Path(__file__).resolve().parents[2] / path


class SettingsError(RuntimeError):
    """Configuration is missing or invalid. The message names variables, never their values."""


def _apim_header(value: str) -> str:
    """Header that carries the APIM key: APIM's default, or the name the customer's APIM is set to (for example api-key)."""
    name = value.strip() or 'Ocp-Apim-Subscription-Key'
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9-]{0,63}', name) or name.lower() in {'authorization', 'mcp-session-id', 'host', 'content-type'}:
        raise SettingsError('WINDCHILL_MCP_APIM_HEADER must be a plain header name, for example api-key.')
    return name


ATTACH_TYPES = ('CR', 'CN', 'PR', 'CAPA', 'NC')


def _attach_enabled(env: Mapping[str, str], outbox: str) -> bool:
    """WINDCHILL_ATTACH_ENABLED=true lets EIF attach its outcome files with wc_attach_file. Off by default: EIF only reads."""
    value = env.get('WINDCHILL_ATTACH_ENABLED', 'false').strip().lower()
    if value not in {'true', 'false', ''}:
        raise SettingsError('WINDCHILL_ATTACH_ENABLED must be true or false.')
    if value == 'true' and not outbox:
        raise SettingsError('WINDCHILL_ATTACH_ENABLED=true needs WINDCHILL_OUTBOX_DIR.')
    return value == 'true'


def _flag(env: Mapping[str, str], name: str) -> bool:
    value = env.get(name, 'false').strip().lower()
    if value not in {'true', 'false', ''}:
        raise SettingsError(f'{name} must be true or false.')
    return value == 'true'


def _status_value(value: str, name: str, default: str) -> str:
    """EIF_STATUS value for a completed result; the Windchill enumeration decides which values exist."""
    text = value.strip().upper() or default
    if not re.fullmatch(r'[A-Z_]{3,40}', text):
        raise SettingsError(f'{name} must be upper-case letters and underscores.')
    return text


def _bom_limits(env: Mapping[str, str]) -> 'bom_sync.BomLimits | None':
    """WINDCHILL_BOM_ENABLED=true adds the affected parts and their whole BOM to each change event (read only, in
    batches). Off by default. Levels and views are not settings: the full structure is read in each part's own view."""
    enabled = env.get('WINDCHILL_BOM_ENABLED', 'false').strip().lower()
    if enabled not in {'true', 'false', ''}:
        raise SettingsError('WINDCHILL_BOM_ENABLED must be true or false.')
    return bom_sync.BomLimits() if enabled == 'true' else None


DEFAULT_MERGE_FAMILIES = ('Windchill to AP242 product alignment', 'Decision ontology')


def _merge_families(env: Mapping[str, str]) -> tuple:
    """The ontology families (names on the ontology stack) whose current versions the orchestration merges."""
    raw = env.get('WINDCHILL_ONTOLOGY_MERGE_FAMILIES', '').strip()
    families = tuple(dict.fromkeys(x.strip() for x in raw.split(';') if x.strip())) if raw else DEFAULT_MERGE_FAMILIES
    if len(families) < 2:
        raise SettingsError('WINDCHILL_ONTOLOGY_MERGE_FAMILIES must name at least two ontology families, separated by semicolons.')
    return families


def _attach_type(value: str) -> str:
    kind = value.strip().upper() or 'CR'
    if kind not in ATTACH_TYPES:
        raise SettingsError(f"WINDCHILL_ATTACH_OBJECT_TYPE must be one of {', '.join(ATTACH_TYPES)}.")
    return kind


@dataclass(frozen=True)
class Settings:
    mcp_url: str
    apim_key: str
    data_base: str
    source_id: str
    event_token: str
    numbers_file: Path | None
    interval_seconds: float
    question: str = event_sync.DEFAULT_QUESTION
    apim_header: str = 'Ocp-Apim-Subscription-Key'
    attach_enabled: bool = False
    attach_object_type: str = 'CR'
    bom_limits: 'bom_sync.BomLimits | None' = None
    escape_write_enabled: bool = False
    orchestrator_enabled: bool = False
    attribute_write_enabled: bool = False
    eif_solution_status: str = 'COMPLETED_IMPLEMENTATION'
    eif_rca_status: str = 'COMPLETED_INVESTIGATION'
    eif_impact_status: str = 'COMPLETED_IMPACT'
    allow_internal_http: bool = False
    discover: bool = False
    discover_since: str = ''
    state_file: Path | None = None
    job_id: str = 'semantic-source-validation'
    job_version: str = '1.1.0'
    agentic_base: str = 'http://127.0.0.1:8012'
    read_token: str = ''
    outbox_dir: Path | None = None
    auto_approve: bool = False
    approval_token: str = ''
    oslc_base: str = 'http://127.0.0.1:8015'
    merge_enabled: bool = False
    merge_families: tuple = ()
    ontology_base: str = 'http://127.0.0.1:8011'
    ontology_token: str = ''
    ontology_refresh_enabled: bool = False
    ontology_config: str = ''
    instance_link_enabled: bool = False

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> 'Settings':
        if env.get('WINDCHILL_MCP_ENABLED', '').strip().lower() != 'true':
            raise SettingsError('WINDCHILL_MCP_ENABLED is not true; the poller is off.')
        required = ['WINDCHILL_MCP_URL', 'EIF_PLM_SOURCE_ID', 'SPEED_EVENT_TOKEN']
        missing = [name for name in required if not env.get(name, '').strip()]
        if missing:
            raise SettingsError('Missing configuration: ' + ', '.join(missing))
        try:
            interval = float(env.get('WINDCHILL_MCP_POLL_SECONDS', '120'))
        except ValueError as exc:
            raise SettingsError('WINDCHILL_MCP_POLL_SECONDS is not a number.') from exc
        if interval < MIN_INTERVAL_SECONDS:
            raise SettingsError(f'WINDCHILL_MCP_POLL_SECONDS must be at least {MIN_INTERVAL_SECONDS:g}.')
        mcp_url = env['WINDCHILL_MCP_URL'].strip()
        data_base = (env.get('EIF_PLM_DATA_BASE', '').strip() or own_service_url('data-pipeline', env))
        allow_internal_http = env.get('ALLOW_INSECURE_INTERNAL_HTTP', '').strip().lower() == 'true'
        _require_secure_url('WINDCHILL_MCP_URL', mcp_url, allow_internal_http)
        _require_secure_url('EIF_PLM_DATA_BASE', data_base, allow_internal_http, env)
        if allow_internal_http and (mcp_url.startswith('http://') or data_base.startswith('http://')):
            log.warning('Plain HTTP is enabled for a private address. Credentials are not encrypted in transit; use only on a trusted internal network.')
        job = env.get('EIF_PLM_PROCESSING_JOB', 'semantic-source-validation:1.1.0').strip()
        job_id, _, job_version = job.partition(':')
        if not contract.NUMBER.match(job_id) or not re.fullmatch(r'\d+\.\d+\.\d+', job_version):
            raise SettingsError('EIF_PLM_PROCESSING_JOB must look like semantic-source-validation:1.1.0.')
        since = env.get('WINDCHILL_MCP_DISCOVER_SINCE', '').strip()
        if since and not contract.SINCE.match(since):
            raise SettingsError('WINDCHILL_MCP_DISCOVER_SINCE must be a UTC time like 2026-12-01T00:00:00Z.')
        agentic_base = (env.get('EIF_AGENTIC_BASE', '').strip() or own_service_url('agentic', env))
        _require_secure_url('EIF_AGENTIC_BASE', agentic_base, allow_internal_http, env)
        numbers_file = env.get('WINDCHILL_MCP_CHANGE_NUMBERS_FILE', '').strip()
        outbox = env.get('WINDCHILL_OUTBOX_DIR', '').strip()
        return cls(
            discover=env.get('WINDCHILL_MCP_DISCOVER', 'true').strip().lower() == 'true',
            discover_since=since,
            state_file=state_file(env),
            job_id=job_id, job_version=job_version, agentic_base=agentic_base,
            read_token=env.get('GRAPH_READ_TOKEN', '').strip(),
            outbox_dir=Path(outbox) if outbox else None,
            auto_approve=_flag(env, 'WINDCHILL_AUTO_APPROVE'),
            approval_token=env.get('DATA_JOB_EXECUTION_TOKEN', '').strip(),
            oslc_base=(env.get('EIF_OSLC_BASE', '').strip() or own_service_url('oslc', env)),
            merge_enabled=_flag(env, 'WINDCHILL_ONTOLOGY_MERGE_ENABLED'),
            merge_families=_merge_families(env),
            ontology_base=(env.get('EIF_ONTOLOGY_BASE', '').strip() or own_service_url('ontology', env)),
            ontology_token=env.get('ONTOLOGY_APPROVAL_TOKEN', '').strip(),
            ontology_refresh_enabled=_flag(env, 'WINDCHILL_ONTOLOGY_REFRESH_ENABLED'),
            ontology_config=env.get('WINDCHILL_ONTOLOGY_CONFIG', '').strip(),
            instance_link_enabled=_flag(env, 'WINDCHILL_INSTANCE_LINK_ENABLED'),
            mcp_url=mcp_url,
            apim_key=env.get('WINDCHILL_MCP_APIM_KEY', '').strip(),
            apim_header=_apim_header(env.get('WINDCHILL_MCP_APIM_HEADER', '')),
            attach_enabled=_attach_enabled(env, outbox),
            attach_object_type=_attach_type(env.get('WINDCHILL_ATTACH_OBJECT_TYPE', '')),
            bom_limits=_bom_limits(env),
            escape_write_enabled=_flag(env, 'WINDCHILL_ESCAPE_WRITE_ENABLED'),
            orchestrator_enabled=_flag(env, 'WINDCHILL_ORCHESTRATOR_ENABLED'),
            attribute_write_enabled=_flag(env, 'WINDCHILL_ATTRIBUTE_WRITE_ENABLED'),
            eif_solution_status=_status_value(env.get('WINDCHILL_EIF_SOLUTION_STATUS', ''), 'WINDCHILL_EIF_SOLUTION_STATUS', 'COMPLETED_IMPLEMENTATION'),
            eif_rca_status=_status_value(env.get('WINDCHILL_EIF_RCA_STATUS', ''), 'WINDCHILL_EIF_RCA_STATUS', 'COMPLETED_INVESTIGATION'),
            eif_impact_status=_status_value(env.get('WINDCHILL_EIF_IMPACT_STATUS', ''), 'WINDCHILL_EIF_IMPACT_STATUS', 'COMPLETED_IMPACT'),
            data_base=data_base,
            source_id=env['EIF_PLM_SOURCE_ID'].strip(),
            event_token=env['SPEED_EVENT_TOKEN'].strip(),
            numbers_file=Path(numbers_file) if numbers_file else None,
            interval_seconds=interval,
            question=env.get('EIF_PLM_DECISION_QUESTION', '').strip() or event_sync.DEFAULT_QUESTION,
            allow_internal_http=allow_internal_http,
        )

    def mcp_headers(self, person_token: str) -> dict[str, str]:
        """Bearer credential for Windchill, plus the APIM key only when one is configured."""
        headers = {'Authorization': f'Bearer {person_token}'} if person_token else {}
        if self.apim_key:
            headers[self.apim_header] = self.apim_key
        return headers


# Returns a bearer token for the person on whose behalf a run is made (OAuth on-behalf-of, see WINDCHILL_MCP_INTEGRATION.md 3).
TokenProvider = Callable[[], Awaitable[str]]


LOOPBACK_HOSTS = {'127.0.0.1', 'localhost', '::1'}


def _is_private_address(host: str | None) -> bool:
    """True when the host is a private IP literal, or a name whose every resolved address is private.

    A name that does not resolve, or that resolves to any public address, is refused.
    The check runs when settings load, so a later DNS change is not seen until the next start.
    """
    if not host:
        return False
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    addresses = {info[4][0].split('%', 1)[0] for info in infos}
    try:
        return bool(addresses) and all(ipaddress.ip_address(address).is_private for address in addresses)
    except ValueError:
        return False


def _require_secure_url(name: str, value: str, allow_internal_http: bool = False, env=None) -> None:
    """Credentials travel in these requests. Plain http is allowed for loopback, for EIF's own services on the private
    address they listen on (EIF_SERVICE_HOST), or for another private IP when explicitly enabled."""
    parsed = urlparse(value)
    if env is not None and parsed.scheme == 'http' and is_own_service(value, env) and _is_private_address(parsed.hostname):
        return
    if parsed.scheme == 'https' and parsed.hostname:
        return
    if parsed.scheme == 'http' and parsed.hostname in LOOPBACK_HOSTS:
        return
    if parsed.scheme == 'http' and allow_internal_http and _is_private_address(parsed.hostname):
        return
    raise SettingsError(f'{name} is refused because keys are sent to it. For an EIF service on a private IP keep http and set ALLOW_INSECURE_INTERNAL_HTTP=true '
                        '(the services have no certificate, so https fails there). For any other address use https.')


def read_change_numbers(path: Path) -> list[str]:
    """Valid, unique change numbers from the file. Invalid lines are skipped and counted, not echoed."""
    numbers: list[str] = []
    invalid = 0
    for raw in path.read_text(encoding='utf-8').splitlines():
        text = raw.strip()
        if not text or text.startswith('#'):
            continue
        if contract.NUMBER.match(text):
            numbers.append(text)
        else:
            invalid += 1
    if invalid:
        log.warning('Skipped %d invalid change number line(s) in the change number file.', invalid)
    return list(dict.fromkeys(numbers))


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


async def poll_cycle(settings: Settings, done: set[str], *, token_provider: TokenProvider,
                     occurred_at: Callable[[], str] = utc_now_iso,
                     mcp_transport: httpx.AsyncBaseTransport | None = None,
                     event_transport: httpx.AsyncBaseTransport | None = None) -> list[event_sync.SubmitResult]:
    """One pass: submit every listed change number not yet done. `done` is updated in place."""
    listed = read_change_numbers(settings.numbers_file) if settings.numbers_file else []
    numbers = [number for number in listed if number not in done]
    if not numbers:
        return []
    person_token = await token_provider()
    results = await event_sync.submit_changes(
        numbers, mcp_url=settings.mcp_url, mcp_headers=settings.mcp_headers(person_token), data_base=settings.data_base,
        source_id=settings.source_id, event_token=settings.event_token, occurred_at=occurred_at(),
        question=settings.question, mcp_transport=mcp_transport, event_transport=event_transport,
        investigation_lookup=investigation_lookup(settings) if event_transport is None else None,
        bom_limits=settings.bom_limits)
    for result in results:
        if result.outcome in DONE_OUTCOMES:
            done.add(result.change_number)
    log.info('Poll cycle: %s', dict(Counter(result.outcome for result in results)))
    return results


def load_state(path: Path | None) -> dict:
    try:
        state = json.loads(path.read_text(encoding='utf-8')) if path and path.is_file() else {}
    except (OSError, ValueError):
        log.warning('The poller state file could not be read; starting from the discovery window.')
        state = {}
    return {'checkpoint': state.get('checkpoint') or '', 'capa_checkpoint': state.get('capa_checkpoint') or '',
            'changes': dict(state.get('changes') or {}), 'process': dict(state.get('process') or {}),
            'eif_writes': dict(state.get('eif_writes') or {}),
            # Kept across restarts: changes EIF could not submit (retried only after an edit) and poller health.
            'submit_failures': dict(state.get('submit_failures') or {}), 'health': dict(state.get('health') or {})}


def record_health(state: dict, error: str | None, at: str | None = None) -> None:
    """Poller health kept in the state, so the process view and the acceptance check can tell 'nothing changed' from
    'Windchill could not be read': last success, the current error and since when it has failed."""
    at = at or datetime.now(timezone.utc).isoformat(timespec='seconds')
    health = state.setdefault('health', {})
    health['last_cycle_at'] = at
    if error is None:
        health.update(last_success_at=at, error=None, failing_since=None, failed_cycles=0)
    else:
        if not health.get('failing_since'):
            health['failing_since'] = at
        health.update(error=error[:400], failed_cycles=int(health.get('failed_cycles') or 0) + 1)


def _save_failure(settings: 'Settings', state: dict, error: str) -> None:
    record_health(state, error)
    try:
        save_state(settings.state_file, state)
    except OSError:
        log.error('Poller health could not be saved to %s.', settings.state_file)


def save_state(path: Path | None, state: dict) -> None:
    if not path:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(state, indent=1, sort_keys=True), encoding='utf-8')
    temporary.replace(path)


def investigation_lookup(settings: Settings):
    """Reads the EIF investigation a Windchill change names (EIF_SOURCE_ID), with the read token. None without one."""
    if not settings.read_token:
        return None

    async def lookup(case_id: str):
        if not contract.NUMBER.match(case_id):
            return None
        async with httpx.AsyncClient(timeout=60) as http:
            response = await http.get(f"{settings.agentic_base.rstrip('/')}/api/v1/change-intelligence/investigations/{case_id}",
                                      headers={'Authorization': f'Bearer {settings.read_token}'})
        if response.status_code == 404:
            return None
        response.raise_for_status()  # an unreadable source is reported, never taken as 'no investigation'
        return response.json()
    return lookup


def record_result(state: dict, result: 'event_sync.SubmitResult') -> None:
    """Track a recorded change. A new event for a known change (new iteration, BOM or evidence) replaces the tracked
    one and starts again at 'recorded'; the earlier tracking id is kept in 'previous'."""
    current = state['changes'].get(result.change_number)
    parts = list(result.affected_parts) or list((current or {}).get('parts') or [])
    if current and current.get('tracking_id') == result.tracking_id:
        current['parts'] = parts
        if result.case_id:
            current['case_id'] = result.case_id
        return
    item = {'stage': 'recorded', 'tracking_id': result.tracking_id, 'parts': parts}
    if result.case_id or (current or {}).get('case_id'):
        item['case_id'] = result.case_id or current['case_id']
    if current and current.get('escape_confirmed_at'):
        item['escape_confirmed_at'] = current['escape_confirmed_at']
    if current and current.get('tracking_id'):
        item['previous'] = [*(current.get('previous') or []), current['tracking_id']][-10:]
        log.info('Change %s has a new event (edited in Windchill or new evidence); it starts again.', result.change_number)
    state['changes'][result.change_number] = item


def own_write(state: dict, kind: str, number: str, modified: str, row: dict | None = None) -> bool:
    """True when the record's edit is EIF's own write-back (attribute_sync), not a user's: the same LastModified
    EIF read back after its write, or (Windchill updates LastModified again a little after an attachment) the same
    content as when the orchestrator last saw it."""
    key = f'{kind}:{number}'
    if not (state.get('eif_writes') or {}).get(key) and not ((state.get('process') or {}).get(key) or {}).get('eif_attributes'):
        return False   # EIF never wrote this record
    if modified and state['eif_writes'].get(key) == modified:
        return True
    if row is None:
        return False
    from .orchestrator import content_fingerprint
    return ((state.get('process') or {}).get(key) or {}).get('modified') == content_fingerprint(row)


async def changes_for_edited_capas(settings: Settings, state: dict, headers: dict[str, str],
                                   transport: httpx.AsyncBaseTransport | None = None) -> list[str]:
    """Tracked changes that share an affected part with a CAPA edited since the CAPA checkpoint, so an escape
    point quality adds on the CAPA reaches the change. Read only. Advances the CAPA checkpoint."""
    since = state.get('capa_checkpoint') or state['checkpoint'] or settings.discover_since or (
        datetime.now(timezone.utc) - timedelta(days=7)).strftime('%Y-%m-%dT%H:%M:%SZ')
    tool, args = contract.changed_capas(since)
    rows = await event_sync.read_all(settings.mcp_url, tool, args, headers, transport)
    edited: set[str] = set()
    start = since
    for row in rows:
        modified = str(row.get('LastModified') or '')
        if not (contract.SINCE.match(modified) and modified > start):
            continue
        since = max(since, modified)
        if own_write(state, 'CAPA', str(row.get('Number') or ''), modified, row):
            continue
        edited |= {str(item.get('Number') or '') for item in row.get('AffectedObjects') or [] if isinstance(item, dict)}
    state['capa_checkpoint'] = since
    edited.discard('')
    if not edited:
        return []
    # A change recorded before parts were kept has no 'parts' yet: read it once, which records them.
    return [number for number, item in state['changes'].items() if 'parts' not in item or edited & set(item['parts'] or [])]


PENDING_STAGES = {'recorded', 'awaiting_approval', 'needs_review'}


async def changes_with_new_escape_point(settings: Settings, state: dict,
                                        transport: httpx.AsyncBaseTransport | None = None) -> list[str]:
    """Pending changes whose EIF case has an escape point confirmed after it was last read, so the new evidence is
    recorded. Reads EIF only."""
    if not settings.read_token:
        return []
    numbers = []
    async with httpx.AsyncClient(timeout=30, transport=transport) as http:
        for number, item in state['changes'].items():
            case = item.get('case_id') or ''
            if item.get('stage') not in PENDING_STAGES or not contract.NUMBER.match(case):
                continue
            try:
                response = await http.get(f"{settings.agentic_base.rstrip('/')}/api/v1/change-intelligence/investigations/{case}",
                                          headers={'Authorization': f'Bearer {settings.read_token}'})
                confirmation = ((response.json() or {}).get('escape_point') or {}).get('confirmation') if response.status_code == 200 else None
            except (httpx.HTTPError, ValueError):
                continue
            confirmed_at = (confirmation or {}).get('confirmed_at')
            if confirmed_at and confirmed_at != item.get('escape_confirmed_at'):
                item['escape_confirmed_at'] = confirmed_at
                item['escape_text'] = confirmation.get('text', '')[:1000]
                item['escape_by'] = confirmation.get('confirmed_by', '')[:128]
                numbers.append(number)
    return numbers


async def write_confirmed_escape_points(settings: Settings, state: dict, numbers: list[str], headers: dict[str, str],
                                        transport: httpx.AsyncBaseTransport | None = None) -> None:
    """Adds the confirmed escape point to each CAPA that shares an affected part with the change and has no
    'Escape point:' line yet (WINDCHILL_ESCAPE_WRITE_ENABLED=true only). Each CAPA is written once."""
    tool, args = contract.capas_with_affected_objects()
    try:
        rows = await event_sync.read_all(settings.mcp_url, tool, args, headers, transport)
    except (client.WindchillMCPError, event_sync.MappingError) as exc:
        log.warning('CAPAs could not be read for the escape-point write: %s', exc)
        return
    for number in numbers:
        item = state['changes'][number]
        parts = set(item.get('parts') or [])
        written = set(item.get('escape_written') or [])
        for row in rows:
            capa, oid = str(row.get('Number') or ''), str(row.get('ID') or '')
            row_parts = {str(a.get('Number') or '') for a in row.get('AffectedObjects') or [] if isinstance(a, dict)}
            if capa in written or not parts & row_parts or event_sync.capa_escape_points([row]):
                continue
            line = (f"Escape point: {item.get('escape_text')} (proposed by EIF, confirmed by {item.get('escape_by')}, "
                    f"{str(item.get('escape_confirmed_at'))[:10]})")
            description = str(row.get('Description') or '').rstrip()
            try:
                tool, args = contract.capa_description_update(oid, (description + chr(10) + line) if description else line)
                result = await client.call_tool(settings.mcp_url, tool, args, headers, transport=transport)
            except (contract.ContractError, client.WindchillMCPError) as exc:
                log.warning('Escape point not written to CAPA %s: %s', capa, exc)
                continue
            if result.get('isError'):
                log.warning('Windchill refused the escape-point write to CAPA %s.', capa)
                continue
            written.add(capa)
            log.info('Confirmed escape point written to Windchill CAPA %s for change %s.', capa, number)
        item['escape_written'] = sorted(written)


def impact_state(settings: Settings, row: dict) -> bool:
    """With the orchestrator on, only a change in the impact agent's state (AI_PENDING) is submitted; an edit in any
    other state (Open, Under Review) starts nothing. Without the orchestrator every edited change is submitted."""
    if not settings.orchestrator_enabled:
        return True
    from . import orchestrator
    value, display = orchestrator._state(row)
    rule = orchestrator.rule_for('CR', value, display)
    return bool(rule and rule.agent == 'impact')


async def discover_changes(settings: Settings, state: dict, headers: dict[str, str],
                           transport: httpx.AsyncBaseTransport | None = None) -> list[str]:
    """Change numbers modified in Windchill since the checkpoint. Advances the checkpoint."""
    since = state['checkpoint'] or settings.discover_since or (
        datetime.now(timezone.utc) - timedelta(days=7)).strftime('%Y-%m-%dT%H:%M:%SZ')
    tool, args = contract.changed_change_requests(since)
    rows = await event_sync.read_all(settings.mcp_url, tool, args, headers, transport)
    numbers = []
    start = since
    for row in rows:
        number, modified = str(row.get('Number') or ''), str(row.get('LastModified') or '')
        # The query is by day; only changes edited after the checkpoint itself are new.
        if not (contract.SINCE.match(modified) and modified > start):
            continue
        if contract.NUMBER.match(number) and not own_write(state, 'CR', number, modified, row) \
                and impact_state(settings, row):
            numbers.append(number)
        since = max(since, modified)
    state['checkpoint'] = since
    return list(dict.fromkeys(numbers))


# After execute, reconcile records the finished processing run; until the run completes EIF answers 409.
NEXT_ACTION = {'submitted': 'accept', 'accepted': 'authorize', 'authorized': 'execute', 'executing': 'reconcile', 'needs_recovery': 'reconcile'}
AUTO_REASON = 'Automated approval by the Windchill orchestration (WINDCHILL_AUTO_APPROVE)'


async def auto_approve(settings: Settings, http: httpx.AsyncClient, number: str, item: dict) -> None:
    """Opt-in unattended approval: accept, authorize and execute the change's event processing with the
    installation credential. Off by default; with an approval directory configured EIF refuses it (named approvers)."""
    change_id = item.get('processing_change_id')
    if not (settings.auto_approve and settings.approval_token and settings.read_token and change_id):
        return
    url = f"{settings.oslc_base.rstrip('/')}/api/v1/change-control/event_changes/{change_id}/request"
    headers = {'Authorization': f'Bearer {settings.approval_token}'}
    for _ in range(len(NEXT_ACTION)):
        view = await http.get(url, headers={'Authorization': f'Bearer {settings.read_token}'})
        if view.status_code != 200:
            log.warning('Change %s: its approval request could not be read (HTTP %s).', number, view.status_code)
            return
        data = view.json()
        change = data.get('change_request') or {}
        action = NEXT_ACTION.get(change.get('state'))
        if not action:
            return
        response = await http.post(url, headers=headers, json={'action': action, 'reason': AUTO_REASON,
                                   'expected_revision': change.get('revision', 0), 'expected_plan_digest': data.get('current_plan_digest')})
        if action == 'reconcile' and response.status_code == 409:
            return  # the processing run is still in progress
        if response.status_code not in (200, 202):
            item['detail'] = f'Automatic {action} refused (HTTP {response.status_code})'
            log.warning('Change %s: automatic %s refused (HTTP %s).', number, action, response.status_code)
            return
        log.info('Change %s: %s (%s) by automated approval.', number, action, change.get('request_number'))


async def advance(settings: Settings, state: dict, *, transport: httpx.AsyncBaseTransport | None = None,
                  mcp_headers: dict[str, str] | None = None) -> Counter:
    """Prepare recorded changes and start decisions. Each step is idempotent on the EIF side."""
    stages: Counter = Counter()
    prepare_base = f"{settings.data_base.rstrip('/')}/api/v1/pipeline/speed/plm/sources/{settings.source_id}/events"
    async with httpx.AsyncClient(timeout=120, transport=transport) as http:
        for number, item in state['changes'].items():
            tracking_id = item.get('tracking_id')
            if not tracking_id:
                continue
            if item.get('stage') == 'recorded':
                response = await http.post(f'{prepare_base}/{tracking_id}/prepare',
                                           json={'job_id': settings.job_id, 'version': settings.job_version},
                                           headers={'Authorization': f'Bearer {settings.event_token}'})
                if response.status_code in (200, 202):
                    data = response.json()
                    item.update(stage='awaiting_approval', eif_change_request=data.get('change_request_number'),
                                processing_change_id=data.get('processing_change_id'))
                elif response.status_code in (404, 409, 422):
                    item.update(stage='needs_review', detail=f'EIF refused to prepare the event (HTTP {response.status_code})')
                    log.warning('Change %s could not be prepared (HTTP %s); review it in Quality Management.', number, response.status_code)
            if item.get('stage') == 'awaiting_approval':
                await auto_approve(settings, http, number, item)
            if item.get('stage') == 'awaiting_approval' and settings.read_token:
                response = await http.post(f"{settings.agentic_base.rstrip('/')}/api/v1/plm-events/{tracking_id}/decision",
                                           headers={'Authorization': f'Bearer {settings.read_token}'})
                if response.status_code in (200, 202):
                    item.update(stage='decision_started', decision_run=(response.json() or {}).get('run_id'))
                # 404 / 409: Change Control has not approved and run the processing yet; try again next cycle.
            if item.get('stage') == 'decision_started' and settings.outbox_dir and settings.read_token:
                await write_outcome(settings, http, number, item, mcp_headers, transport)
            if item.get('stage') == 'outcome_written' and settings.attach_enabled and mcp_headers is not None:
                await attach_outcome(settings, number, item, mcp_headers, transport=transport)
            stages[item.get('stage', 'unknown')] += 1
    return stages


OUTCOME_CONTRACT = 'eif-windchill-outcome-v1'


def merge_sources(stack: dict, families: tuple) -> list[str] | None:
    """The newest source version of each family by registration time (not an earlier merge result, and newer drafts
    win over an older approved version), or None when a family has no source version."""
    found = {}
    for layer in stack.get('layers') or []:
        for item in layer.get('ontologies') or []:
            if item.get('family') in families:
                versions = [v for v in [item, *(item.get('history') or [])]
                            if v.get('ontology_id') and not str(v['ontology_id']).startswith('merged_')]
                if versions:
                    found[item['family']] = str(max(versions, key=lambda v: str(v.get('created_at') or ''))['ontology_id'])
    return [found[f] for f in families] if all(f in found for f in families) else None


async def ontology_merge(settings: Settings, state: dict, transport: httpx.AsyncBaseTransport | None = None) -> str:
    """Reuse the ontology service's governed merge: when a source family has a new current version, create a merge
    preview. Applying it stays with a person on the Ontology page, as for a merge started by hand."""
    async with httpx.AsyncClient(timeout=120, transport=transport) as http:
        view = await http.get(f"{settings.ontology_base.rstrip('/')}/api/v1/ontologies/stack",
                              headers={'Authorization': f'Bearer {settings.read_token}'})
        view.raise_for_status()
        sources = merge_sources(view.json(), settings.merge_families)
        if not sources:
            return 'sources not registered'
        done = state.get('ontology_merge') or {}
        if done.get('sources') == sources:
            return 'up to date'
        reply = await http.post(f"{settings.ontology_base.rstrip('/')}/api/v1/ontologies/merges/preview",
                                headers={'Authorization': f'Bearer {settings.ontology_token}'},
                                json={'source_ontology_ids': sources, 'ontology_name': 'Merged ' + ' + '.join(settings.merge_families),
                                      'prefix': 'merged', 'description': 'Merge preview created by the Windchill orchestration.'})
        reply.raise_for_status()
        preview = reply.json()
    state['ontology_merge'] = {'sources': sources, 'preview_id': preview.get('preview_id'), 'at': utc_now_iso()}
    return f"preview {preview.get('preview_id')} for {', '.join(sources)}"


def outcome_document(number: str, decision: dict, approvals: list[dict], lessons: list[dict] | None = None) -> dict:
    """The JSON Windchill attaches to the change. Advisory: it records EIF's decision, it changes nothing."""
    run = decision.get('decision') or {}
    result = run.get('result') or {}
    case = decision.get('decision_case') or result.get('decision_case') or {}
    item = case.get('affected_item') or {}
    return {
        'contract': OUTCOME_CONTRACT,
        'windchill': {'change_number': number, 'object_id': item.get('id'), 'iteration': item.get('revision')},
        'eif': {'change_request_number': case.get('change_request_number'), 'change_order_number': case.get('change_order_number'),
                'case_id': case.get('source_issue_id'), 'decision_run_id': run.get('run_id'), 'completed_at': run.get('completed_at')},
        'decision': {key: result.get(key) for key in ('disposition', 'summary', 'rationale', 'next_action', 'recommendation')},
        'evidence': result.get('source_references') or [],
        # Readable basis for the record: what was found (type and source record) and how each option was covered.
        'findings': [{'type': f.get('finding_type'), 'record': f.get('source_record_iri') or f.get('finding_iri')}
                     for f in ((result.get('investigation') or {}).get('findings') or []) if isinstance(f, dict)],
        'options': [{'option': o.get('option_iri'), 'coverage': o.get('finding_coverage')}
                    for o in result.get('options') or [] if isinstance(o, dict)],
        # Past cases the investigation weighed (Engineering ODS organizational memory), and how each fared then.
        'precedents': result.get('precedents') if isinstance(result.get('precedents'), dict) else None,
        # Approved lessons from earlier changes and CAPAs on the same parts (learning agent, quality-reviewed).
        'lessons': lessons or [],
        'approvals': approvals,
        'advisory_only': True,
    }


def _approvals(change: dict) -> list[dict]:
    request = change.get('change_request') or change
    return [{'action': row.get('action'), 'by': row.get('actor') or row.get('by'), 'at': row.get('at') or row.get('timestamp'),
             'automatic': row.get('reason') == AUTO_REASON}
            for row in request.get('history') or [] if isinstance(row, dict) and row.get('action') in {'accept', 'authorize', 'execute'}]


MAX_LINK_READS = 3


async def linked_records(settings: Settings, http: httpx.AsyncClient, number: str, item: dict, mcp_headers: dict[str, str],
                         transport=None) -> dict | None:
    """The linked CAPAs and past records of a change. None: not readable now, try again next cycle (MAX_LINK_READS times,
    then the record says that they could not be read)."""
    from . import linked_quality

    async def read(tool, args):
        return await event_sync.read_all(settings.mcp_url, tool, args, mcp_headers, transport)

    async def stored(path):
        response = await http.get(f"{settings.agentic_base.rstrip('/')}/api/v1/change-intelligence/{path}",
                                  headers={'Authorization': f'Bearer {settings.read_token}'})
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()
    try:
        found = await linked_quality.collect(number, read, stored)
    except Exception as exc:  # noqa: BLE001 - the outcome is still written, and says what is missing
        item['link_reads'] = item.get('link_reads', 0) + 1
        log.warning('Linked records of change %s could not be read (%s), try %d of %d.', number, type(exc).__name__, item['link_reads'], MAX_LINK_READS)
        if item['link_reads'] < MAX_LINK_READS:
            return None
        found = {'capas': [], 'history': [], 'unread': True}
    item.pop('link_reads', None)
    return found


async def write_outcome(settings: Settings, http: httpx.AsyncClient, number: str, item: dict, mcp_headers: dict[str, str] | None = None,
                        transport=None) -> None:
    """Writes <change>-<iteration>.json and its .sha256 to the outbox once the decision has completed. A redone decision
    for the same iteration is written beside it as -r2, -r3, so it is attached too (outcome_files.py)."""
    headers = {'Authorization': f'Bearer {settings.read_token}'}
    response = await http.get(f"{settings.agentic_base.rstrip('/')}/api/v1/plm-events/{item['tracking_id']}/decision", headers=headers)
    if response.status_code != 200 or not ((response.json() or {}).get('decision') or {}).get('completed_at'):
        return
    approvals: list[dict] = []
    if item.get('processing_change_id'):
        change = await http.get(f"{settings.data_base.rstrip('/')}/api/v1/pipeline/speed/event-changes/{item['processing_change_id']}/change", headers=headers)
        if change.status_code == 200:
            approvals = _approvals(change.json())
    from backend.agentic_service.change_workspace import lessons_for_parts  # noqa: PLC0415
    document = outcome_document(number, response.json(), approvals, lessons_for_parts(item.get('parts') or []))
    if mcp_headers is not None:
        from . import linked_quality
        found = await linked_records(settings, http, number, item, mcp_headers, transport)
        if found is None:
            return
        document = linked_quality.apply(document, found)
    from . import disposition
    analysis = disposition.analyse(document)
    if analysis:
        document['disposition_analysis'] = analysis
    iteration = re.sub(r'[^A-Za-z0-9._-]', '_', str(document['windchill']['iteration'] or 'unknown'))
    content = json.dumps(document, indent=1, sort_keys=True).encode('utf-8')
    digest = __import__('hashlib').sha256(content).hexdigest()
    settings.outbox_dir.mkdir(parents=True, exist_ok=True)
    from . import outcome_files
    stem = outcome_files.stem_for(settings.outbox_dir, f'{number}-{iteration}', digest)
    target = settings.outbox_dir / f'{stem}.json'
    temporary = target.with_suffix('.part')
    temporary.write_bytes(content)
    temporary.replace(target)  # Windchill never sees a half-written file.
    (settings.outbox_dir / f'{target.name}.sha256').write_text(f'{digest}  {target.name}' + chr(10), encoding='utf-8')
    try:
        from . import outcome_pdf
        pdf = settings.outbox_dir / f'{target.stem}.pdf'
        pdf.with_suffix('.part').write_bytes(outcome_pdf.render(document, digest, outcome_files.revision_of(stem)))
        pdf.with_suffix('.part').replace(pdf)
    except ImportError:
        log.warning('PDF copy skipped: matplotlib is not installed in this runtime. The JSON outcome was written.')
    item.update(stage='outcome_written', outcome_file=target.name, outcome_sha256=digest)
    log.info('Outcome for change %s written to the outbox.', number)


MAX_UNCONFIRMED = 3


async def _listed_attachments(settings: Settings, number: str, headers: dict[str, str], transport) -> dict[str, list] | None:
    """Windchill's own attachment list for the change; None when it cannot be read (nothing is concluded from that)."""
    from . import outcome_files
    if settings.attach_object_type != 'CR':
        return None
    try:
        return await outcome_files.attachments(settings.mcp_url, [number], headers, transport)
    except (client.WindchillMCPError, event_sync.MappingError, contract.ContractError) as exc:
        log.warning('Attachments of change %s could not be read (%s).', number, type(exc).__name__)
        return None


async def attach_outcome(settings: Settings, number: str, item: dict, headers: dict[str, str], *,
                         transport: httpx.AsyncBaseTransport | None = None) -> None:
    """Attaches the outcome JSON and PDF to the Windchill change with wc_attach_file. Runs only when
    WINDCHILL_ATTACH_ENABLED=true. Each file is sent once; a failure is retried next cycle. The change is 'attached'
    only when Windchill lists both files; a file it does not list is sent again, at most MAX_UNCONFIRMED times."""
    from . import outcome_files
    attached = set(item.get('attached') or [])
    json_name = item.get('outcome_file') or ''
    names = [json_name, json_name[:-5] + '.pdf' if json_name.endswith('.json') else '']
    files = {n: (settings.outbox_dir / n).stat().st_size for n in names if n and (settings.outbox_dir / n).is_file()}
    listed = await _listed_attachments(settings, number, headers, transport)
    if listed is not None and number not in listed:
        item.update(stage='needs_review', detail='The change is no longer in Windchill; its outcome was not attached.')
        log.warning('Change %s is no longer in Windchill; its outcome was not attached.', number)
        return
    for name, size in files.items():
        if listed is not None and outcome_files.holds(listed[number], name, size):
            attached.add(name)   # already there, for example after an interrupted cycle
    item['attached'] = sorted(attached)
    for name in [n for n in names if n and n not in attached]:
        path = settings.outbox_dir / name
        if not path.is_file():
            continue
        content = path.read_bytes()
        if name == json_name and __import__('hashlib').sha256(content).hexdigest() != item.get('outcome_sha256'):
            item.update(stage='needs_review', detail='Outcome file changed after it was written; not attached.')
            log.warning('Outcome for change %s changed on disk; it was not attached.', number)
            return
        tool, args = contract.attach_file(settings.attach_object_type, number, name, content)
        try:
            result = await client.call_tool(settings.mcp_url, tool, args, headers, transport=transport)
        except client.WindchillMCPError as exc:
            log.warning('Attaching %s to change %s failed: %s', name, number, exc)
            return
        if result.get('isError'):
            log.warning('Windchill refused to attach %s to change %s.', name, number)
            return
        attached.add(name)
        item['attached'] = sorted(attached)
    listed = await _listed_attachments(settings, number, headers, transport)
    missing = [] if listed is None else [n for n, size in files.items() if not outcome_files.holds(listed.get(number, []), n, size)]
    if missing:
        item['attached'] = sorted(attached - set(missing))
        item['unconfirmed'] = item.get('unconfirmed', 0) + 1
        log.warning('Windchill accepted but does not list %s on change %s (check %d of %d).', ', '.join(missing), number,
                    item['unconfirmed'], MAX_UNCONFIRMED)
        if item['unconfirmed'] >= MAX_UNCONFIRMED:
            item.update(stage='needs_review', detail='Windchill does not list the attached outcome files.')
        return
    item.pop('unconfirmed', None)
    if all(n in attached for n in files):
        item['stage'] = 'attached'
        log.info('Outcome files attached to Windchill change %s.', number)


async def run(settings: Settings, *, token_provider: TokenProvider, cycles: int | None = None,
              sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
    """Run poll cycles every `interval_seconds`. `cycles=None` runs until stopped."""
    state = load_state(settings.state_file)
    done: set[str] = {number for number, item in state['changes'].items() if item.get('tracking_id')}
    completed = 0
    # Lifecycle: what this poller run does, so a log read later shows its switches (names and states only, no secrets).
    from . import orchestrator as _orchestrator
    log.info('Windchill poller started: every %ss; discover %s; orchestrator %s; attribute write %s; attach %s; '
             'agent states %s; retries %s; last success %s.', f'{settings.interval_seconds:g}', settings.discover,
             settings.orchestrator_enabled, settings.attribute_write_enabled, settings.attach_enabled,
             {r.agent: '/'.join(r.states) for r in _orchestrator.RULES}, _orchestrator.MAX_ATTEMPTS,
             (state.get('health') or {}).get('last_success_at') or 'never')
    while cycles is None or completed < cycles:
        eif_steps_ran = False
        try:
            from . import process_requests
            taken = process_requests.take(settings.state_file, state) if settings.state_file and settings.orchestrator_enabled else None
            if taken:
                save_state(settings.state_file, state)
                taken.unlink()
            if settings.discover:
                headers = settings.mcp_headers(await token_provider())
                # Edited changes come back with a newer LastModified, so they are read again: a new iteration, BOM or
                # evidence makes a new event; the same content is answered as already recorded.
                found = await discover_changes(settings, state, headers)
                if completed == 0:
                    # Changes recorded before parts and case ids were kept are read once, which records them.
                    found += [n for n, item in state['changes'].items() if 'parts' not in item and n not in found]
                found += [n for n in await changes_for_edited_capas(settings, state, headers) if n not in found]
                confirmed = await changes_with_new_escape_point(settings, state)
                if settings.escape_write_enabled:
                    # Every confirmed escape point not yet written, so a failed write is tried again next cycle.
                    unwritten = [n for n, item in state['changes'].items() if item.get('escape_text') and not item.get('escape_written')]
                    if unwritten:
                        await write_confirmed_escape_points(settings, state, unwritten, headers)
                found += [n for n in confirmed if n not in found]
                found += [n for n in take_reread_requests(settings) if n not in found]
                if found:
                    results = await event_sync.submit_changes(
                        found, mcp_url=settings.mcp_url, mcp_headers=headers, data_base=settings.data_base,
                        source_id=settings.source_id, event_token=settings.event_token, occurred_at=utc_now_iso(),
                        question=settings.question, investigation_lookup=investigation_lookup(settings),
                        bom_limits=settings.bom_limits)
                    note_submit_results(state, results)
                    for result in results:
                        if result.outcome in DONE_OUTCOMES and result.tracking_id:
                            done.add(result.change_number)
                            record_result(state, result)
                    log.info('Discovered %d change(s): %s', len(found), dict(Counter(result.outcome for result in results)))
            cycle_results = await poll_cycle(settings, done, token_provider=token_provider)
            note_submit_results(state, cycle_results)
            for result in cycle_results:
                if result.outcome in DONE_OUTCOMES and result.tracking_id:
                    record_result(state, result)
            attach_headers = settings.mcp_headers(await token_provider()) if settings.attach_enabled else None
            log.info('Change stages: %s', dict(await advance(settings, state, mcp_headers=attach_headers)))
            # The agent steps must not stop the poller: an unexpected error is logged and the next cycle tries again.
            if settings.orchestrator_enabled:
                from . import orchestrator
                try:
                    log.info('Process agents: %s', await orchestrator.cycle(settings, state, settings.mcp_headers(await token_provider())))
                except Exception:  # noqa: BLE001
                    log.exception('Process agents failed this cycle.')
            if settings.ontology_refresh_enabled:
                from . import ontology_refresh

                async def map_changes(numbers, headers):
                    return await event_sync.submit_changes(
                        numbers, mcp_url=settings.mcp_url, mcp_headers=headers, data_base=settings.data_base,
                        source_id=settings.source_id, event_token=settings.event_token, occurred_at=utc_now_iso(),
                        question=settings.question, bom_limits=settings.bom_limits, map_only=True)
                try:
                    log.info('Windchill ontology: %s', await ontology_refresh.refresh(
                        settings, state, settings.mcp_headers(await token_provider()), map_changes=map_changes))
                except Exception:  # noqa: BLE001
                    log.exception('The Windchill ontology could not be refreshed this cycle.')
            eif_steps_ran = True
            await run_eif_only_steps(settings, state)
            if settings.attribute_write_enabled:
                from . import attribute_sync
                try:
                    log.info('EIF attributes: %s', await attribute_sync.writeback(settings, state, settings.mcp_headers(await token_provider()), attach=settings.attach_enabled))
                except Exception:  # noqa: BLE001
                    log.exception('EIF attribute write-back failed this cycle.')
                try:
                    corrected = await attribute_sync.correct_former_reviews(settings, state, settings.mcp_headers(await token_provider()))
                    if corrected:
                        log.info('EIF review sentences: %s', corrected)
                except Exception:  # noqa: BLE001
                    log.exception('The review sentences could not be corrected this cycle.')
            if (state.get('health') or {}).get('error'):
                log.info('Windchill polls recovered after %s failed cycle(s) since %s.',
                         state['health'].get('failed_cycles'), state['health'].get('failing_since'))
            record_health(state, None)
            save_state(settings.state_file, state)
        except OSError as exc:
            log.error('Poll cycle could not read the change number file: %s', type(exc).__name__)
            _save_failure(settings, state, f'Change number file could not be read ({type(exc).__name__}).')
        except (ValueError, client.WindchillMCPError, httpx.HTTPError) as exc:
            # Bad bytes in the number file, or a response that is not usable. Keep polling. Mapping and Windchill MCP
            # errors carry no secrets (change, field, HTTP status and the server's reason), so they are logged in full.
            detail = f': {str(exc)[:300]}' if isinstance(exc, (event_sync.MappingError, client.WindchillMCPError)) else ''
            log.error('Poll cycle failed and will retry: %s%s', type(exc).__name__, detail)
            _save_failure(settings, state, f'{type(exc).__name__}{detail}')
        if not eif_steps_ran:
            # A Windchill step failed before the EIF-only steps; they need no Windchill, so they still run this cycle.
            await run_eif_only_steps(settings, state)
            try:
                save_state(settings.state_file, state)
            except OSError:
                log.error('Poller state could not be saved to %s.', settings.state_file)
        completed += 1
        if cycles is None or completed < cycles:
            await sleep(settings.interval_seconds)


async def run_eif_only_steps(settings: 'Settings', state: dict) -> None:
    """Steps that read and write only EIF (ontology merge preview, instance linking). Each is guarded on its own, so
    they run while Windchill is down and one failing step does not stop the other."""
    if settings.merge_enabled:
        try:
            log.info('Ontology merge: %s', await ontology_merge(settings, state))
        except Exception:  # noqa: BLE001
            log.exception('The ontology merge preview failed this cycle.')
    if settings.instance_link_enabled:
        from . import instance_link
        try:
            log.info('Instance linking: %s', await instance_link.cycle(state))
        except Exception:  # noqa: BLE001
            log.exception('Instance linking failed this cycle; it is tried again on the next cycle.')


def reread_file(settings: 'Settings') -> Path:
    return settings.state_file.with_name('reread-requests.txt')


def request_reread(settings: 'Settings', numbers: list[str]) -> list[str]:
    """Asks the running poller to read these changes again on its next cycle (for example after a mapping change).
    Only valid change numbers are written; the poller owns its state file, so nothing else is touched."""
    valid = [n for n in numbers if contract.NUMBER.match(n)]
    if valid:
        with reread_file(settings).open('a', encoding='utf-8') as handle:
            handle.write(''.join(n + chr(10) for n in valid))
    return valid


NOT_SUBMITTED = ('failed', 'rejected', 'not_found')


def note_submit_results(state: dict, results) -> None:
    """Keep why a change could not be submitted (for example no affected objects), so the process view and Windchill
    show the reason instead of waiting; a later successful submit clears it."""
    failures = state.setdefault('submit_failures', {})
    for result in results:
        if result.outcome in NOT_SUBMITTED:
            detail = str(result.detail or result.outcome)[:300]
            if failures.get(result.change_number, {}).get('detail') != detail:
                log.warning('Change %s was not submitted: %s', result.change_number, detail)
            failures[result.change_number] = {'detail': detail, 'at': utc_now_iso()}
        elif result.outcome in DONE_OUTCOMES:
            failures.pop(result.change_number, None)
    from . import ontology_refresh
    ontology_refresh.remember(state, [r for r in results if r.outcome in DONE_OUTCOMES])


def take_reread_requests(settings: 'Settings') -> list[str]:
    path = reread_file(settings)
    try:
        text = path.read_text(encoding='utf-8')
        path.unlink()
    except FileNotFoundError:
        return []
    numbers = list(dict.fromkeys(n.strip() for n in text.splitlines() if contract.NUMBER.match(n.strip())))
    if numbers:
        log.info('Re-reading on request: %s', ', '.join(numbers))
    return numbers


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Submit Windchill changes to EIF as PLM events.')
    parser.add_argument('--once', action='store_true', help='run one cycle and exit')
    parser.add_argument('--reread', nargs='+', metavar='CHANGE', help='ask the running poller to read these changes again, then exit')
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s %(message)s')
    try:
        settings = Settings.from_env()
    except SettingsError as exc:
        log.error('%s', exc)
        return 2
    if args.reread:
        queued = request_reread(settings, args.reread)
        log.info('Queued for the next poll: %s', ', '.join(queued) or 'nothing (no valid change number)')
        return 0 if queued else 2
    try:
        token_provider = build_token_provider()
    except SettingsError as exc:
        log.error('%s', exc)
        return 2
    if token_provider is None:
        log.error('No Windchill credential is configured. Set WINDCHILL_MCP_SERVICE_TOKEN in the environment. Nothing was sent.')
        return 2
    asyncio.run(run(settings, token_provider=token_provider, cycles=1 if args.once else None))
    return 0


def build_token_provider(env: Mapping[str, str] = os.environ) -> TokenProvider | None:
    """A service credential for Windchill, read from WINDCHILL_MCP_SERVICE_TOKEN. None means the poller refuses to run.

    Windchill applies this account's rights to every event, so per-person attribution is not recorded.
    """
    mode = env.get('WINDCHILL_MCP_AUTH', 'service-token').strip().lower()
    if mode == 'mcp-managed':
        # The MCP server authenticates to Windchill itself; EIF sends no Windchill credential.
        # Without this explicit acknowledgement, a mistyped or copied setting would silently drop authentication.
        if env.get('WINDCHILL_MCP_AUTH_ACKNOWLEDGED', '').strip() != 'true':
            raise SettingsError('WINDCHILL_MCP_AUTH=mcp-managed requires WINDCHILL_MCP_AUTH_ACKNOWLEDGED=true: the MCP server must enforce Windchill authentication.')

        async def managed() -> str:
            return ''
        return managed
    if mode != 'service-token':
        raise SettingsError('WINDCHILL_MCP_AUTH must be service-token or mcp-managed.')
    token = env.get('WINDCHILL_MCP_SERVICE_TOKEN', '').strip()
    if not token:
        return None

    async def provider() -> str:
        return token
    return provider


if __name__ == '__main__':
    raise SystemExit(main())
