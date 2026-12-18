"""Windchill MCP tool calls EIF makes, as the server publishes them (tools/list on the APIM-published endpoint).

Each builder returns (tool name, arguments). Values are validated before they reach an OData filter or a path, so
user-visible identifiers cannot change the query. Only read tools are built here; write tools are not used.
"""
from __future__ import annotations

import re

TOOL_QUERY = 'wc_query'
TOOL_INVOKE_ACTION = 'wc_invoke_action'
TOOL_BOM = 'wf_get_n_level_bom'

SINCE = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
NUMBER = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')
OID = re.compile(r'^OR:[A-Za-z0-9_.]{1,200}:[0-9]{1,20}$')

CAPA_EXPAND = 'AffectedObjects,PrimarySite,AdditionalSites,PrimaryRelatedPersonOrLocation'
PART_STRUCTURE_PATH = ("Parts('{oid}')/PTC.ProdMgmt.GetPartStructure?$expand=Components($expand=Part($select=ID,Name,Number,Version,State,View,ObjectType),"
                       "PartUse($select=ID,LineNumber,Quantity),Occurrence;$levels=max)")


class ContractError(ValueError):
    """An identifier does not match what Windchill accepts; nothing is sent."""


def _number(value: str) -> str:
    text = str(value or '').strip()
    if not NUMBER.match(text):
        raise ContractError(f'Windchill number {text!r} is not valid (letters, digits, dots, dashes, underscores; up to 64).')
    return text


def _oid(value: str) -> str:
    text = str(value or '').strip()
    if not OID.match(text):
        raise ContractError(f'Windchill OID {text!r} is not valid (expected OR:<type>:<id>).')
    return text


def change_request_with_affected_objects(number: str) -> tuple[str, dict]:
    """Change request by number, with its affected objects."""
    return TOOL_QUERY, {'domain': 'ChangeMgmt', 'entity_set': 'ChangeRequests',
                        'filter': f"Number eq '{_number(number)}'", 'expand': 'AffectedObjects'}


def capa_with_affected_objects_and_sites(number: str) -> tuple[str, dict]:
    """CAPA by number, with affected objects, sites and the related person or location."""
    return TOOL_QUERY, {'domain': 'CAPA', 'entity_set': 'CAPAs',
                        'filter': f"Number eq '{_number(number)}'", 'expand': CAPA_EXPAND}


def bom_by_number(number: str, view: str = 'Design') -> tuple[str, dict]:
    """Multi-level part structure by part number."""
    view = str(view or '').strip()
    if not re.match(r'^[A-Za-z]{1,32}$', view):
        raise ContractError(f'BOM view {view!r} is not valid.')
    return TOOL_BOM, {'view': view, 'number': _number(number), 'confirm': True}


def bom_by_oid(oid: str) -> tuple[str, dict]:
    """Multi-level part structure by part OID (GetPartStructure action)."""
    return TOOL_INVOKE_ACTION, {'domain': 'ProdMgmt', 'path': PART_STRUCTURE_PATH.format(oid=_oid(oid)), 'confirm': True}


def changed_change_requests(since: str, top: int = 200) -> tuple[str, dict]:
    """Change requests modified after `since` (UTC, YYYY-MM-DDTHH:MM:SSZ), oldest first. Read only."""
    if not SINCE.match(since or ''):
        raise ContractError('since must be a UTC time like 2026-12-01T00:00:00Z')
    # Windchill compares this filter by date only (checked live 2026-12-10: 'gt 2026-12-10T04:00:32Z' misses a change
    # edited at 04:03:38Z that day). Query from the start of the previous day; the caller compares the full time.
    from datetime import datetime, timedelta
    day = (datetime.strptime(since[:10], '%Y-%m-%d') - timedelta(days=1)).strftime('%Y-%m-%dT00:00:00Z')
    return TOOL_QUERY, {'domain': 'ChangeMgmt', 'entity_set': 'ChangeRequests', 'filter': f'LastModified gt {day}',
                        'select': 'Number,LastModified,State', 'orderby': 'LastModified asc', 'top': max(1, min(int(top), 200))}


def capas_with_affected_objects(top: int = 200) -> tuple[str, dict]:
    """CAPAs with their summary text and affected objects, newest first. Read only."""
    return TOOL_QUERY, {'domain': 'CAPA', 'entity_set': 'CAPAs', 'expand': 'AffectedObjects',
                        'orderby': 'LastModified desc', 'top': max(1, min(int(top), 500))}


def record_attachments(numbers: list[str], kind: str = 'CR') -> tuple[str, dict]:
    """CAPAs or change requests by number with their attachment list (names and sizes). Read only."""
    unique = list(dict.fromkeys(_number(n) for n in numbers))
    if not 0 < len(unique) <= 50:
        raise ContractError('Read 1 to 50 records at a time.')
    domain, entity_set = EIF_TARGETS[kind]
    return TOOL_QUERY, {'domain': domain, 'entity_set': entity_set, 'expand': 'Attachments',
                        'filter': ' or '.join(f"Number eq '{n}'" for n in unique)}


def change_with_references(number: str) -> tuple[str, dict]:
    """One change request with its affected objects and the records linked to it as references (for example a CAPA). Read only."""
    return TOOL_QUERY, {'domain': 'ChangeMgmt', 'entity_set': 'ChangeRequests', 'filter': f"Number eq '{_number(number)}'",
                        'expand': 'AffectedObjects,ReferenceObjects'}


TOOL_ATTACH = 'wc_attach_file'
ATTACH_NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.(json|pdf)$')


def attach_file(object_type: str, number: str, file_name: str, content: bytes) -> tuple[str, dict]:
    """Attach one EIF outcome file to a Windchill object. A write: used only when WINDCHILL_ATTACH_ENABLED=true."""
    if not ATTACH_NAME.match(file_name):
        raise ValueError('Attachment name must be a plain .json or .pdf file name.')
    return TOOL_ATTACH, {'object_type': object_type, 'number': _number(number), 'file_name': file_name,
                         'content_base64': __import__('base64').b64encode(content).decode('ascii'), 'confirm': True}


VIEW = re.compile(r'^[A-Za-z][A-Za-z0-9 _-]{0,39}$')
# 'Uses' lists usage links (quantity, line number) that each name the child part; 'UsedBy' lists the parent parts.
PART_LINKS = {'down': 'Uses($expand=Uses)', 'up': 'UsedBy'}


def part_with_links(number: str, view: str, direction: str) -> tuple[str, dict]:
    """One part in one view with its BOM links: 'down' = the parts it uses, 'up' = the parts that use it. Read only (GET)."""
    if direction not in PART_LINKS:
        raise ContractError('direction must be down or up.')
    text = str(view or '').strip()
    if not VIEW.match(text):
        raise ContractError(f'Windchill view {text!r} is not valid.')
    return TOOL_QUERY, {'domain': 'ProdMgmt', 'entity_set': 'Parts',
                        'filter': f"Number eq '{_number(number)}' and View eq '{text}'", 'expand': PART_LINKS[direction]}


def parts_with_links(numbers: list[str], view: str, direction: str) -> tuple[str, dict]:
    """Several parts in one view with their BOM links, in one read (GET). Same shape as part_with_links."""
    if direction not in PART_LINKS:
        raise ContractError('direction must be down or up.')
    text = str(view or '').strip()
    if not VIEW.match(text):
        raise ContractError(f'Windchill view {text!r} is not valid.')
    unique = list(dict.fromkeys(_number(n) for n in numbers))
    if not 0 < len(unique) <= 50:
        raise ContractError('Read 1 to 50 parts at a time.')
    either = ' or '.join(f"Number eq '{n}'" for n in unique)
    return TOOL_QUERY, {'domain': 'ProdMgmt', 'entity_set': 'Parts', 'filter': f"({either}) and View eq '{text}'",
                        'expand': PART_LINKS[direction]}


SEARCH_TERM = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')


def parts_containing(terms: list[str], top: int = 50) -> tuple[str, dict]:
    """Parts whose number or name contains every term (Windchill ignores case). Read only (GET)."""
    if not terms or not all(SEARCH_TERM.match(t) for t in terms):
        raise ContractError('Search words may hold letters, digits, dots, dashes and underscores.')
    words = ' and '.join(f"(contains(Number,'{t}') or contains(Name,'{t}'))" for t in terms)
    return TOOL_QUERY, {'domain': 'ProdMgmt', 'entity_set': 'Parts', 'filter': words, 'orderby': 'Number asc',
                        'top': max(1, min(int(top), 201))}


def part_views(number: str) -> tuple[str, dict]:
    """One part in every view it has. Read only (GET)."""
    return TOOL_QUERY, {'domain': 'ProdMgmt', 'entity_set': 'Parts', 'filter': f"Number eq '{_number(number)}'"}


def changed_capas(since: str, top: int = 100) -> tuple[str, dict]:
    """The most recently modified CAPAs with their affected objects, newest first. Read only. The CAPA domain returns
    no rows for a LastModified filter (checked live on 2026-12-09), so the caller compares LastModified with `since`."""
    if not SINCE.match(str(since or '')):
        raise ContractError('since must be a UTC time like 2026-12-01T00:00:00Z.')
    return TOOL_QUERY, {'domain': 'CAPA', 'entity_set': 'CAPAs', 'expand': 'AffectedObjects',
                        'orderby': 'LastModified desc', 'top': max(1, min(int(top), 500))}


TOOL_WRITE = 'wc_write_entity'


def capa_description_update(oid: str, description: str) -> tuple[str, dict]:
    """PATCH one CAPA's Description. A write: used only when WINDCHILL_ESCAPE_WRITE_ENABLED=true, and only with an
    escape point a quality reviewer confirmed in EIF."""
    text = str(description or '')
    if not 0 < len(text) <= 4000:
        raise ContractError('Description must be 1 to 4000 characters.')
    return TOOL_WRITE, {'method': 'PATCH', 'domain': 'CAPA', 'path': f"CAPAs('{_oid(oid)}')",
                        'body': {'Description': text}, 'confirm': True}


EIF_ATTRIBUTES = {'CAPA': {'EIF_SOURCE_ID', 'EIF_STATUS', 'EIF_INV_SUMMAY', 'EIF_RCA', 'EIF_SOLU_OPTIONS', 'EIF_RECOMM_OPTION'},
                  'CR': {'EIF_SOURCE_ID', 'EIF_STATUS', 'EIF_IMPACT_SUMMARY'}}
EIF_TARGETS = {'CAPA': ('CAPA', 'CAPAs'), 'CR': ('ChangeMgmt', 'ChangeRequests')}


def last_modified(kind: str, number: str) -> tuple[str, dict]:
    """LastModified of one CAPA or change request. Read only."""
    domain, entity_set = EIF_TARGETS[kind]
    return TOOL_QUERY, {'domain': domain, 'entity_set': entity_set, 'filter': f"Number eq '{_number(number)}'",
                        'select': 'Number,LastModified'}


def change_reservation(oid: str, reserve: bool) -> tuple[str, dict]:
    """Reserve (or release) a change request: Windchill updates a change only while the caller has it reserved."""
    action = 'Reserve' if reserve else 'UndoReservation'
    return TOOL_INVOKE_ACTION, {'domain': 'ChangeMgmt', 'path': f"ChangeRequests('{_oid(oid)}')/PTC.ChangeMgmt.{action}", 'confirm': True}


def eif_attributes_update(kind: str, oid: str, values: dict, odata_type: str = '') -> tuple[str, dict]:
    """PATCH the EIF attributes of one CAPA or change request. A write: used only when
    WINDCHILL_ATTRIBUTE_WRITE_ENABLED=true, and only with results a person approved in EIF (or a PENDING/FAILED status)."""
    if kind not in EIF_TARGETS:
        raise ContractError(f'EIF attributes are written to CAPA or CR, not {kind!r}.')
    unknown = set(values) - EIF_ATTRIBUTES[kind]
    if unknown or 'EIF_STATUS' not in values:
        raise ContractError(f'EIF attributes for {kind} must include EIF_STATUS and only {sorted(EIF_ATTRIBUTES[kind])}.')
    body = {}
    for key, value in values.items():
        if value is None and key not in ('EIF_STATUS', 'EIF_SOURCE_ID'):
            body[key] = None   # clears text left from an earlier result
            continue
        text = str(value or '')
        if not 0 < len(text.encode('utf-8')) <= 500:
            raise ContractError(f'{key} must be 1 to 500 characters (Windchill limit).')
        body[key] = {'Value': text} if key == 'EIF_STATUS' else text  # EIF_STATUS is an enumeration in Windchill
    if odata_type:
        # A change request subtype (for example #PTC.ChangeMgmt.REQUEST) holds the EIF attributes; the base type does not.
        if not re.fullmatch(r'#PTC\.[A-Za-z]+\.[A-Za-z0-9_]+', odata_type):
            raise ContractError(f'OData type {odata_type!r} is not valid.')
        body = {'@odata.type': odata_type, **body}
    domain, entity_set = EIF_TARGETS[kind]
    return TOOL_WRITE, {'method': 'PATCH', 'domain': domain, 'path': f"{entity_set}('{_oid(oid)}')", 'body': body, 'confirm': True}
