"""Evidence for a root cause analysis of one Windchill quality record (nonconformance, problem report or CAPA).

Read only (wc_query, GET). Every fact gets an evidence id (E1, E2, ...) and names its source: the Windchill number of
the record it came from, or the EIF record id. The RCA agent may cite only these ids.

Collected:
- the record itself: problem text, type and code, where and when, containment, lot/serial of each affected object
- related quality and change records that share an affected part (NC, PR, CAPA, change requests), so repeats show
- each affected part: revision, state, make/buy, material and dimension attributes, and its parent and child parts
- documents and operations named on related changes (for example the grinding operation OP-020)
- manufacturing process plans and operations whose name matches an affected part
- EIF investigation evidence (measurements, tests) for related changes that name an EIF case, matched by lot
"""
from __future__ import annotations

import re
from typing import Any, Awaitable, Callable

from . import contract

RowReader = Callable[[str, dict], Awaitable[list[dict[str, Any]]]]
InvestigationLookup = Callable[[str], Awaitable[dict[str, Any] | None]]

KINDS = {
    'NC': ('NC', 'Nonconformances', 'Nonconformance'),
    'PR': ('ChangeMgmt', 'ProblemReports', 'Problem report'),
    'CAPA': ('CAPA', 'CAPAs', 'CAPA'),
}
RELATED = (('NC', 'NC'), ('PR', 'PR'), ('CAPA', 'CAPA'))
TEXT_FIELDS = ('Description', 'AdditionalDetails', 'RequestAdditionalInformation', 'ReviewAdditionalInformation',
               'ProblemDescription', 'Reason', 'Resolution')
CODE_FIELDS = ('NonconformanceType', 'PrimaryCode', 'PrimaryCodePath', 'SourceType', 'SubjectType', 'ControlAuthority',
               'ReviewOutcome', 'Category', 'Priority', 'Severity')
PART_FIELDS = ('Version', 'State', 'Source', 'DefaultUnit', 'FolderLocation')
LOT = re.compile(r'(?:lot[\s:_-]*)?(\d{2}-\d{3})', re.I)
STOP = {'the', 'and', 'for', 'part', 'assembly', 'motor'}


TAG = re.compile(r'<[^>]+>')


def _v(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get('Display') or value.get('Value')
    return ' '.join(TAG.sub(' ', str(value)).split()) if value not in (None, '', [], {}) else ''


def _lot(text: str) -> str:
    match = LOT.search(text or '')
    return match.group(1) if match else ''


class Facts:
    def __init__(self) -> None:
        self.items: list[dict[str, str]] = []
        self._seen: set[tuple[str, str]] = set()

    def add(self, source: str, kind: str, text: str) -> str | None:
        text = ' '.join(str(text or '').split())[:600]
        if not text or (source, text) in self._seen:
            return None
        self._seen.add((source, text))
        eid = f'E{len(self.items) + 1}'
        self.items.append({'id': eid, 'source': source, 'kind': kind, 'text': text})
        return eid


class SourceUnavailable(Exception):
    """Windchill could not be read (as opposed to: read, and the record is not there)."""


async def _rows(read_rows: RowReader, args: dict) -> list[dict[str, Any]]:
    try:
        return await read_rows(contract.TOOL_QUERY, args)
    except Exception:  # a source that cannot be read becomes a gap, never a failure of the whole analysis
        return []


def record_query(kind: str, number: str) -> dict:
    if kind not in KINDS:
        raise contract.ContractError('kind must be NC, PR or CAPA.')
    domain, entity_set, _ = KINDS[kind]
    return {'domain': domain, 'entity_set': entity_set, 'filter': f"Number eq '{contract._number(number)}'",
            'expand': 'AffectedObjects'}


def list_query(kind: str, top: int = 100) -> dict:
    domain, entity_set, _ = KINDS[kind]
    return {'domain': domain, 'entity_set': entity_set, 'expand': 'AffectedObjects', 'orderby': 'LastModified desc',
            'top': max(1, min(int(top), 200))}


def affected(row: dict) -> list[dict[str, str]]:
    out = []
    for item in row.get('AffectedObjects') or []:
        if not isinstance(item, dict):
            continue
        subject = item.get('Subject') if isinstance(item.get('Subject'), dict) else {}
        number = _v(item.get('Number')) or _v(subject.get('Number'))
        if contract.NUMBER.match(number):
            out.append({'number': number, 'name': _v(item.get('Name')) or _v(subject.get('Name')),
                        'lot': _v(item.get('LotSerialNumber')) or _v(item.get('CapaLotNumber'))})
    return out


async def collect(kind: str, number: str, read_rows: RowReader,
                  investigation_lookup: InvestigationLookup | None = None,
                  part_attributes: dict[str, str] | None = None) -> dict[str, Any]:
    """{record, facts, gaps} for one NC, PR or CAPA. Raises LookupError when the record is not in Windchill.

    part_attributes ({attribute: meaning}) adds customer part attributes to each part fact; by default the
    approved Windchill attribute profile is used, and without one only the standard and EIF_ attributes are read.
    """
    from . import attribute_profile
    profiled = attribute_profile.active_attributes() if part_attributes is None else part_attributes
    try:  # the record itself must be read: a failed read is not 'not found'
        rows = await read_rows(contract.TOOL_QUERY, record_query(kind, number))
    except Exception as exc:  # noqa: BLE001 - any transport or MCP failure
        raise SourceUnavailable(f'Windchill could not be read for {KINDS[kind][2]} {number}: {exc}') from exc
    if not rows:
        raise LookupError(f'{KINDS[kind][2]} {number} was not found in Windchill.')
    row = rows[0]
    facts, gaps = Facts(), []
    label = KINDS[kind][2]
    items = affected(row)
    parts = {i['number'] for i in items}
    lots = {_lot(i['lot']) for i in items if _lot(i['lot'])}

    facts.add(number, 'problem', f"{label} {number}: {_v(row.get('Name'))} (state {_v(row.get('State')) or 'unknown'}).")
    for field in TEXT_FIELDS:
        if _v(row.get(field)):
            facts.add(number, 'problem', f'{field}: {_v(row.get(field))}')
    codes = [f'{f} {_v(row.get(f))}' for f in CODE_FIELDS if _v(row.get(f))]
    if codes:
        facts.add(number, 'classification', '; '.join(codes))
    for field in ('OccurrenceDate', 'DateFileOpened', 'CreatedOn'):
        if _v(row.get(field)):
            facts.add(number, 'when', f'{field} {_v(row.get(field))[:10]}')
            break
    for item in items:
        facts.add(number, 'affected', f"Affected {item['number']} {item['name']}" + (f", {item['lot']}" if item['lot'] else ''))
    if not items:
        gaps.append(f'{label} {number} names no affected objects.')

    # Related quality and change records on the same parts.
    related_cases: set[str] = set()
    for other_kind, _ in RELATED:
        for other in await _rows(read_rows, list_query(other_kind)):
            other_number = _v(other.get('Number'))
            shared = parts & {i['number'] for i in affected(other)}
            if other_number == number or not shared:
                continue
            text = ' '.join(_v(other.get(f)) for f in ('Description', 'AdditionalDetails') if _v(other.get(f)))
            facts.add(other_number, 'related', f"{KINDS[other_kind][2]} {other_number} on {', '.join(sorted(shared))}: "
                                               f"{_v(other.get('Name'))} (state {_v(other.get('State'))}). {text}")
    changes = await _rows(read_rows, {'domain': 'ChangeMgmt', 'entity_set': 'ChangeRequests', 'expand': 'AffectedObjects',
                                      'orderby': 'LastModified desc', 'top': 200})
    documents: dict[str, str] = {}
    for change in changes:
        objects = affected(change)
        shared = parts & {o['number'] for o in objects}
        if not shared:
            continue
        change_number = _v(change.get('Number'))
        facts.add(change_number, 'change', f"Change {change_number} on {', '.join(sorted(shared))}: {_v(change.get('Name'))} "
                                           f"(state {_v(change.get('State'))}). {_v(change.get('Description'))}")
        for o in objects:
            if o['number'] not in parts:
                documents.setdefault(o['number'], o['name'])
                facts.add(change_number, 'change', f"Change {change_number} also affects {o['number']} {o['name']}.")
        case = _v(change.get('EIF_SOURCE_ID'))
        if case.startswith('EIF-'):
            case = ''  # EIF's own write-back (EIF-IMPACT:..., EIF-SOL:...), not a link to an investigation case
        if case and investigation_lookup:
            related_cases.add(case)

    related_objects = sorted(documents)   # also affected by a change on these parts: real records, outside their structure

    # Affected parts: attributes and structure.
    from . import bom_sync
    for part in sorted(parts):
        found = await _rows(read_rows, {'domain': 'ProdMgmt', 'entity_set': 'Parts',
                                        'filter': f"Number eq '{part}' and View eq 'Design'", 'expand': 'Uses($expand=Uses),UsedBy'})
        if not found:
            gaps.append(f'Part {part} could not be read in the Design view.')
            continue
        p = found[0]
        details = [f'{f} {_v(p.get(f))}' for f in PART_FIELDS if _v(p.get(f))]
        details += [f'{k} {_v(v)}' for k, v in p.items() if k.startswith('EIF_') and k != 'EIF_DATA_ORIGIN' and _v(v)]
        details += attribute_profile.part_details(p, profiled)
        facts.add(part, 'part', f"Part {part} {_v(p.get('Name'))}: " + '; '.join(details))
        uses = [bom_sync._text(link.get('Uses') or {}, 'Number') for link in p.get('Uses') or [] if isinstance(link, dict)]
        used_by = [bom_sync._text(parent, 'Number') for parent in p.get('UsedBy') or [] if isinstance(parent, dict)]
        if [u for u in uses if u]:
            facts.add(part, 'structure', f"{part} uses {', '.join(sorted({u for u in uses if u}))}.")
        if [u for u in used_by if u]:
            facts.add(part, 'structure', f"{part} is used in {', '.join(sorted({u for u in used_by if u}))}.")

    # Process plans and operations that name an affected part.
    names = {w.lower() for i in items for w in re.findall(r'[A-Za-z]{4,}', i['name'])} - STOP
    for entity_set, kind_label in (('MPMProcessPlans', 'process plan'), ('MPMOperations', 'operation')):
        for plan in await _rows(read_rows, {'domain': 'QMS', 'entity_set': entity_set, 'top': 200}):
            title = _v(plan.get('Name'))
            if names & {w.lower() for w in re.findall(r'[A-Za-z]{4,}', title)}:
                facts.add(_v(plan.get('Number')), 'process', f"Manufacturing {kind_label} {_v(plan.get('Number'))}: {title}. "
                                                              f"{_v(plan.get('Description'))}")
    for doc_number, doc_name in documents.items():
        if doc_number in {f['source'] for f in facts.items if f['kind'] == 'process'}:
            continue
        if re.search(r'(?i)\b(op|operation|grind|machin|process|spec|instruction|procedure)', f'{doc_number} {doc_name}'):
            facts.add(doc_number, 'process', f'Operation or specification {doc_number}: {doc_name} (named on a related change).')

    # EIF evidence (measurements and tests) for the same lot.
    for case in sorted(related_cases):
        try:
            investigation = await investigation_lookup(case) if investigation_lookup else None
        except Exception:
            investigation = None
        if not investigation:
            gaps.append(f'EIF investigation {case} could not be read.')
            continue
        for e in investigation.get('evidence') or []:
            lot = _lot(str(e.get('lot') or ''))
            if lots and lot and lot not in lots:
                tag = ' (comparison lot)'
            else:
                tag = ''
            facts.add(str(e.get('id')), 'measurement', f"{e.get('title')}{tag}: lot {e.get('lot') or 'n/a'}, value {e.get('value') if e.get('value') is not None else 'n/a'}, result {e.get('result') or 'n/a'}.")
    if not any(f['kind'] == 'measurement' for f in facts.items):
        gaps.append('No measurement or test evidence is linked (no related change names an EIF case).')
    if not any(f['kind'] == 'process' for f in facts.items):
        gaps.append('No manufacturing process plan or operation could be linked to the affected parts.')

    return {'record': {'kind': kind, 'number': number, 'title': _v(row.get('Name')), 'state': _v(row.get('State')),
                       'parts': sorted(parts), 'lots': sorted(lots)},
            'facts': facts.items, 'gaps': gaps, 'related_objects': related_objects}
