"""Windchill change -> EIF PLM event.

Reads one change request through the published `wc_query` tool, maps it to the body that
`POST /api/v1/pipeline/speed/plm/sources/{source_id}/events` accepts, and posts it.

Only the submit step is built here. The step that finds which changes are new (the change-list tool) is not
published by the Windchill MCP server yet, so the caller supplies the change numbers.
"""
from __future__ import annotations

import logging

import dataclasses
import json
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Iterable

import httpx

from . import client, contract

log = logging.getLogger(__name__)


ITERATION = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')
SOURCE_STANDARD = 'Windchill'
DEFAULT_QUESTION = 'Is this change a permanent correction? Assess the affected objects and decide.'
MAX_AFFECTED = 200


class MappingError(ValueError):
    """The Windchill result does not contain what an EIF event needs."""


@dataclass(frozen=True)
class SubmitResult:
    change_number: str
    outcome: str          # accepted | idempotent | conflict | rejected | not_found | failed
    detail: str = ''
    tracking_id: str | None = None
    affected_parts: tuple[str, ...] = ()   # affected object numbers, so a later CAPA edit can find this change
    case_id: str = ''                      # EIF case (EIF_SOURCE_ID) the change names, if any
    concepts: dict | None = dataclasses.field(default=None, compare=False)  # Windchill types, attributes and links in the posted records


def concepts(records: dict[str, Any]) -> dict[str, Any]:
    """The Windchill types (with their attributes) and link kinds in one event's records."""
    types: dict[str, set] = {}
    links: set = set()
    for entity in records.get('entities') or []:
        kind = str(entity.get('source_type') or '').strip()
        if kind:
            types.setdefault(kind, set()).update(str(k) for k in (entity.get('attributes') or {}))
    for link in records.get('relationships') or []:
        kind = str(link.get('source_type') or '').strip()
        if kind:
            links.add(kind)
    return {'types': {k: sorted(v) for k, v in sorted(types.items())}, 'links': sorted(links)}


def _text_payload(result: dict[str, Any]) -> Any:
    if result.get('isError'):
        raise MappingError('Windchill reported a tool error for the change query.')
    texts = [item.get('text', '') for item in result.get('content') or [] if item.get('type') == 'text']
    if not texts:
        raise MappingError('Windchill returned no text content.')
    try:
        return json.loads(texts[0])
    except json.JSONDecodeError as exc:
        raise MappingError('Windchill returned text that is not JSON.') from exc


def rows_from_result(result: dict[str, Any]) -> list[dict[str, Any]]:
    """Accept a collection ({"value": [...]}) or a bare list. Field names are checked against the server (see docs)."""
    payload = _text_payload(result)
    rows = payload.get('value') if isinstance(payload, dict) else payload
    if rows is None and isinstance(payload, dict) and 'Components' in payload:
        rows = [payload]   # GetPartStructure returns one structure item, the root part, not a collection
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise MappingError('Windchill change query did not return a list of objects.')
    return rows


MAX_ROWS = 10000   # safety stop for one paged read
SERVER_PAGE = 25   # Windchill's page size for large sets (parts, documents)


async def read_all(mcp_url: str, tool: str, args: dict[str, Any], headers: dict[str, str],
                   transport: httpx.AsyncBaseTransport | None = None, max_rows: int = MAX_ROWS) -> list[dict[str, Any]]:
    """All rows of a wc_query, following Windchill paging. Windchill returns some sets 25 rows at a time (parts and
    documents, checked live 2026-12-10) with a next link; `skip` reads the following page. Other tools: one call.
    `top` in args stays the caller's total limit."""
    if tool != contract.TOOL_QUERY:
        return rows_from_result(await client.call_tool(mcp_url, tool, args, headers, transport=transport))
    limit = min(int(args.get('top') or max_rows), max_rows)
    start = int(args.get('skip') or 0)
    rows: list[dict[str, Any]] = []
    previous_first = None
    for _ in range(limit // SERVER_PAGE + 2):   # bounded: never more calls than pages that can fit the limit
        if len(rows) >= limit:
            break
        asked = limit - len(rows)
        result = await client.call_tool(mcp_url, tool, {**args, 'top': asked, **({'skip': start + len(rows)} if rows or start else {})},
                                        headers, transport=transport)
        page = rows_from_result(result)
        if not page or (previous_first is not None and page[0] == previous_first):
            break                         # empty page, or Windchill ignored skip and repeated the page
        previous_first = page[0]
        rows.extend(page)
        payload = _text_payload(result)
        if isinstance(payload, dict) and payload.get('@odata.nextLink'):
            continue                      # Windchill says there is more
        if len(page) >= asked or len(page) % SERVER_PAGE:
            break                         # empty, everything asked for, or a short last page
        # A full server page with no link: ask once more; an empty page ends the read.
    return rows[:limit]


def _first(row: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ''


def change_to_event(row: dict[str, Any], *, occurred_at: str, question: str = DEFAULT_QUESTION) -> dict[str, Any]:
    """Map one ChangeRequest row (with AffectedObjects) to the PLM event body. Raises MappingError if a required field is missing."""
    number = _first(row, 'Number')
    if not contract.NUMBER.match(number):
        raise MappingError('Change row has no valid Number.')
    oid = _first(row, 'ID', 'id')
    if not contract.OID.match(oid):
        raise MappingError(f'Change {number} has no valid object ID.')
    iteration = _first(row, 'Iteration', 'Revision', 'iteration', 'revision', 'Version')
    if not iteration:
        # Change requests that are not revision-controlled return an empty Revision and no Version.
        # The VersionID still identifies this exact version, so it keeps event ids idempotent.
        version_id = re.search(r':(\d+)$', _first(row, 'VersionID') or '')
        iteration = f'v{version_id.group(1)}' if version_id else ''
    if not ITERATION.match(iteration):
        raise MappingError(f'Change {number} has no valid iteration or revision.')
    state_value = row.get('State')
    state = _first(state_value, 'Value', 'Display') if isinstance(state_value, dict) else _first(row, 'State', 'state')
    eif_case = _first(row, 'EIF_SOURCE_ID')
    if eif_case.startswith('EIF-'):
        eif_case = ''   # EIF's own write-back (attribute_sync), not a link to an EIF investigation case
    if eif_case and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}', eif_case):
        eif_case = ''
    affected = row.get('AffectedObjects') or []
    if not isinstance(affected, list):
        raise MappingError(f'Change {number} has an unexpected AffectedObjects value.')
    affected_ids = [_first(item, 'ID', 'id') for item in affected if isinstance(item, dict)]
    affected_ids = [item for item in affected_ids if contract.OID.match(item)][:MAX_AFFECTED]
    if not affected_ids:
        raise MappingError(f'Change {number} has no affected objects with a valid ID.')

    body = {
        'event_id': f'{number}-{iteration}'[:128],
        'standard': SOURCE_STANDARD,
        'occurred_at': occurred_at[:64],
        'object_id': oid,
        'revision': iteration[:128],
        'decision_question': question[:2000],
        'records': {
            'change_number': number,
            'name': _first(row, 'Name')[:512],
            'state': state[:128],
            'affected_object_ids': affected_ids,
            # CEIM source record (Windchill mapping pack), so EIF can validate and process the change.
            'entities': [{'source_type': 'ChangeRequest', 'source_id': number,
                          'attributes': {'name': _first(row, 'Name')[:512], 'state': state[:128]}}],
        },
        'change_id': number[:256],
        # The case EIF tracks: the linked EIF investigation when Windchill records one, else the change itself.
        'issue_id': (eif_case or number)[:256],
    }
    return body


# Returns the EIF investigation for a case id (GET /api/v1/change-intelligence/investigations/{id}), or None.
InvestigationLookup = Callable[[str], Awaitable['dict[str, Any] | None']]


def attach_investigation(body: dict[str, Any], investigation: dict[str, Any] | None) -> dict[str, Any]:
    """Add the investigation's decision projection, so the agent can check recorded evidence.

    The change is referenced by IRI (the projection's change request), and the event id carries a digest of the
    projection: new evidence is a new event, while the same evidence stays idempotent.
    """
    from . import decision_projection
    if not investigation:
        return body
    change_iri = 'urn:windchill:change:' + body['change_id']
    projection = decision_projection.build(investigation, change_iri)
    if not projection:
        return body
    import hashlib
    digest = hashlib.sha256(projection['turtle'].encode()).hexdigest()[:12]
    return {**body, 'change_id': change_iri, 'event_id': f"{body['event_id']}-e{digest}"[:128],
            'decision_type': 'permanent_correction', 'decision_projection': projection,
            'configuration_context': 'urn:eif:configuration:' + investigation['configuration']}


ESCAPE_FIELDS = ('Description', 'RequestAdditionalInformation', 'ReviewAdditionalInformation')
ESCAPE_MARK = re.compile(r'(?im)^\s*escape point\s*:\s*(\S.*)$')


def capa_escape_points(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """CAPAs whose Summary or Request additional information records an `Escape point:` line.

    The CAPA Investigation tab is not published by the Windchill API, so quality copies the finding into one of
    these fields. Each result names the CAPA, the finding text and the affected part numbers it applies to.
    """
    found = []
    for row in rows:
        number = _first(row, 'Number')
        text = next((m.group(1).strip() for field in ESCAPE_FIELDS
                     for m in [ESCAPE_MARK.search(str(row.get(field) or ''))] if m), '')
        parts = {_first(item, 'Number') for item in row.get('AffectedObjects') or [] if isinstance(item, dict)}
        if contract.NUMBER.match(number) and text and parts - {''}:
            found.append({'capa': number, 'finding': text[:2000], 'parts': sorted(parts - {''})})
    return found


def add_escape_points(investigation: dict[str, Any] | None, escapes: list[dict[str, Any]],
                      affected_parts: set[str]) -> dict[str, Any] | None:
    """Adds each matching CAPA as escape-point evidence (record = the Windchill CAPA number) to the investigation."""
    if not investigation:
        return investigation
    matched = sorted(e['capa'] for e in escapes if affected_parts.intersection(e['parts']))
    if not matched:
        return investigation
    findings = dict(investigation.get('findings') or {})
    findings['escape_point'] = sorted(set(findings.get('escape_point') or []) | set(matched))
    return {**investigation, 'findings': findings}


def tracking_id_for(source_id: str, event_id: str) -> str:
    """The id EIF gives a recorded event (same digest as the data pipeline), so a repeat submit can still be followed."""
    import hashlib
    value = json.dumps([source_id, event_id], sort_keys=True, separators=(',', ':'), default=str)
    return 'plm-' + hashlib.sha256(value.encode()).hexdigest()


async def _read_escape_points(mcp_url, headers, transport) -> list[dict[str, Any]]:
    tool, args = contract.capas_with_affected_objects()
    try:
        return capa_escape_points(await read_all(mcp_url, tool, args, headers, transport))
    except (client.WindchillMCPError, MappingError) as exc:
        # Without escape points every change waits for evidence; say why instead of failing quietly.
        log.warning('CAPA escape points could not be read from Windchill (%s); changes are assessed without them.', type(exc).__name__)
        return []


def _event_url(data_base: str, source_id: str) -> str:
    return f"{data_base.rstrip('/')}/api/v1/pipeline/speed/plm/sources/{source_id}/events"


async def _post_event(http: httpx.AsyncClient, url: str, body: dict[str, Any], token: str) -> SubmitResult:
    number = body['records']['change_number']
    response = await http.post(url, json=body, headers={'Authorization': f'Bearer {token}'})
    source_id = url.rstrip('/').rsplit('/', 2)[-2]
    known = tracking_id_for(source_id, body['event_id'])
    if response.status_code in (200, 202):
        try:
            data = response.json() if response.content else {}
        except ValueError:
            return SubmitResult(number, 'failed', detail='EIF returned a response that is not JSON')
        if not isinstance(data, dict):
            return SubmitResult(number, 'failed', detail='EIF returned an unexpected response')
        outcome = 'idempotent' if data.get('idempotent') else 'accepted'
        return SubmitResult(number, outcome, tracking_id=data.get('tracking_id') or known)
    if response.status_code == 409:
        return SubmitResult(number, 'conflict', detail='event already recorded for this version', tracking_id=known)
    if response.status_code == 422:
        return SubmitResult(number, 'rejected', detail='EIF rejected the event (validation)')
    if response.status_code == 404:
        return SubmitResult(number, 'rejected', detail='source is not approved, enabled or owned by this token')
    return SubmitResult(number, 'failed', detail=f'EIF returned HTTP {response.status_code}')


async def _attach_structure(body: dict[str, Any], number: str, row: dict[str, Any], mcp_url: str,
                            mcp_headers: dict[str, str], transport: httpx.AsyncBaseTransport | None, limits: Any) -> dict[str, Any]:
    """Add the affected parts, documents and BOM links to the event (read only). The event id carries a digest of
    the structure, so a changed BOM is a new event and the same BOM stays idempotent."""
    from . import bom_sync
    import hashlib

    async def read_rows(tool: str, args: dict) -> list[dict[str, Any]]:
        return await read_all(mcp_url, tool, args, mcp_headers, transport)

    structure = await bom_sync.collect(number, row.get('AffectedObjects') or [], read_rows, limits)
    if not structure['entities']:
        return body
    records = dict(body['records'])
    records['entities'] = [*records['entities'], *structure['entities']]
    records['relationships'] = structure['relationships']
    if structure['truncated']:
        records['structure_truncated'] = True
    digest = hashlib.sha256(json.dumps([structure['entities'], structure['relationships']], sort_keys=True).encode()).hexdigest()[:12]
    return {**body, 'records': records, 'event_id': f"{body['event_id']}-b{digest}"[:128]}


async def submit_changes(change_numbers: Iterable[str], *, mcp_url: str, mcp_headers: dict[str, str],
                         data_base: str, source_id: str, event_token: str, occurred_at: str,
                         question: str = DEFAULT_QUESTION, mcp_transport: httpx.AsyncBaseTransport | None = None,
                         event_transport: httpx.AsyncBaseTransport | None = None,
                         investigation_lookup: InvestigationLookup | None = None,
                         bom_limits: 'Any | None' = None, map_only: bool = False) -> list[SubmitResult]:
    """Read each change through wc_query, map it and post it to EIF. One result per change number; nothing is raised per change.
    map_only reads and maps without posting (outcome 'mapped'), for the Windchill ontology backfill."""
    results: list[SubmitResult] = []
    escapes: list[dict[str, Any]] | None = None
    url = _event_url(data_base, source_id)
    async with httpx.AsyncClient(timeout=60, transport=event_transport) as http:
        for number in change_numbers:
            tool, args = contract.change_request_with_affected_objects(number)
            try:
                raw = await client.call_tool(mcp_url, tool, args, mcp_headers, transport=mcp_transport)
                rows = rows_from_result(raw)
            except (client.WindchillMCPError, MappingError) as exc:
                results.append(SubmitResult(number, 'failed', detail=str(exc)))
                continue
            if not rows:
                results.append(SubmitResult(number, 'not_found', detail='no change with this number'))
                continue
            try:
                body = change_to_event(rows[0], occurred_at=occurred_at, question=question)
            except MappingError as exc:
                results.append(SubmitResult(number, 'failed', detail=str(exc)))
                continue
            if bom_limits is not None:
                body = await _attach_structure(body, number, rows[0], mcp_url, mcp_headers, mcp_transport, bom_limits)
            if map_only:
                results.append(SubmitResult(number, 'mapped', concepts=concepts(body.get('records') or {})))
                continue
            if investigation_lookup and body['issue_id'] != body['change_id']:
                try:
                    if escapes is None:
                        escapes = await _read_escape_points(mcp_url, mcp_headers, mcp_transport)
                    parts = {_first(item, 'Number') for item in rows[0].get('AffectedObjects') or [] if isinstance(item, dict)}
                    investigation = add_escape_points(await investigation_lookup(body['issue_id']), escapes, parts - {''})
                    body = attach_investigation(body, investigation)
                except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                    # No evidence attached: the decision holds for evidence, which is the safe outcome. Say why.
                    log.warning('Change %s: EIF investigation %s could not be attached (%s); the decision will ask for evidence.',
                                number, body['issue_id'], type(exc).__name__)
            try:
                posted = await _post_event(http, url, body, event_token)
                numbers = tuple(sorted({_first(item, 'Number') for item in rows[0].get('AffectedObjects') or [] if isinstance(item, dict)} - {''}))
                case = body['issue_id'] if body['issue_id'] != number else ''
                results.append(dataclasses.replace(posted, affected_parts=numbers, case_id=case,
                                                   concepts=concepts(body.get('records') or {})))
            except httpx.HTTPError:
                results.append(SubmitResult(number, 'failed', detail='EIF is not reachable'))
    return results
