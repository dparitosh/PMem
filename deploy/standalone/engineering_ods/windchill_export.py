"""Generate Windchill demo load CSVs from the Engineering ODS bearing scenario.

usage: python windchill_export.py [scenario.json] [output_dir]

Produces ordered, metadata-only CSV files (parts, design and manufacturing BOM,
documents, part-document and document-document links, problem report, change
request, change notice, affected/resulting objects, attribute definitions and an
EIF identity map). Every Windchill object carries EIF_SOURCE_ID so EIF can match
it back to the scenario record. Values come only from scenario.json; nothing is
invented except the Windchill placement (container, folders, lifecycle) listed in
SETTINGS, which sites should adjust.
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SETTINGS = {
    'container': '/wt.inf.container.OrgContainer=Demo Organization/wt.pdmlink.PDMLinkProduct=IM-1500 Induction Motor',
    'lifecycle': 'Basic',
    'state': 'INWORK',
    'folders': {'part': '/Default/Design', 'mfg': '/Default/Manufacturing', 'doc': '/Default/Engineering Evidence',
                'quality': '/Default/Quality', 'history': '/Default/Lessons and History', 'change': '/Default/Change'},
}

# Scenario part records -> Windchill part masters (number, version from the scenario).
PARTS = {
    'MTR-IM-1500-B': {'number': 'IM-1500', 'name': 'IM-1500 Induction Motor', 'source': 'make', 'endItem': 'true'},
    'ASM-ROT-1500-B': {'number': 'ASM-ROT-1500', 'name': 'Rotor Bearing Assembly', 'source': 'make'},
    'SHAFT-1500-B': {'number': 'SHAFT-1500', 'name': 'Rotor Shaft', 'source': 'make'},
    'HOUS-1500-B': {'number': 'HOUS-1500', 'name': 'Bearing Housing', 'source': 'make'},
    'BRG-6206-CN-A': {'number': 'BRG-6206-CN', 'name': 'Bearing 6206 CN Clearance', 'source': 'buy'},
    'BRG-6206-C3-B': {'number': 'BRG-6206-C3', 'name': 'Bearing 6206 C3 Clearance', 'source': 'buy'},
    'BRG-6306-CN-A': {'number': 'BRG-6306-CN', 'name': 'Bearing 6306 CN Clearance (Upsize Candidate)', 'source': 'buy'},
}
# Manufacturing-view part versions implied by the MBOM lines.
MFG_PARTS = ['ASM-ROT-1500-B', 'SHAFT-1500-B', 'BRG-6206-CN-A']

DOC_CATEGORY = {
    'CAD-SHAFT-B': ('Design Reference', 'doc'), 'PMI-SEAT-B': ('PMI Characteristic', 'doc'),
    'REQ-ENVELOPE-001': ('Requirement', 'doc'), 'REQ-SPEED-001': ('Requirement', 'doc'),
    'REQ-TEMP-001': ('Requirement', 'doc'), 'REQ-VIB-001': ('Requirement', 'doc'),
    'MBSE-BEARING-SUPPORT-B': ('System Model Context', 'doc'), 'RULE-FIT-001': ('Design Review Rule', 'doc'),
    'OP-020-B': ('Process Operation', 'mfg'), 'OP-030-B': ('Process Operation', 'mfg'),
    'QIF-117-001': ('Inspection Result', 'quality'), 'QIF-118-001': ('Inspection Result', 'quality'),
    'TEST-117-THERMAL': ('Test Report', 'quality'), 'TEST-118-THERMAL': ('Test Report', 'quality'),
    'VALIDATE-A': ('Validation Test', 'quality'), 'VALIDATE-B': ('Validation Test', 'quality'),
    'VALIDATE-C': ('Validation Test', 'quality'), 'VALIDATE-D': ('Validation Test', 'quality'),
    'OPT-A': ('Corrective Action Option', 'change'), 'OPT-B': ('Corrective Action Option', 'change'),
    'OPT-C': ('Corrective Action Option', 'change'), 'OPT-D': ('Corrective Action Option', 'change'),
    'DEC-2026-031': ('Decision Record', 'change'), 'LESSON-2026-031': ('Lesson Proposal', 'history'),
    '8D-2024-017': ('Historical 8D Investigation', 'history'),
    '8D-2024-017-OPT-A': ('Historical Option', 'history'), '8D-2024-017-OPT-B': ('Historical Option', 'history'),
    '8D-2024-017-OPT-C': ('Historical Option', 'history'), '8D-2024-017-OPT-D': ('Historical Option', 'history'),
}
# Revision-B records whose scenario data carries no explicit revision attribute.
DOC_REVISION = {'PMI-SEAT-B': 'B', 'MBSE-BEARING-SUPPORT-B': 'B'}
OPTION_NAMES = {'OPT-A': 'Option A - Upsize bearing', 'OPT-B': 'Option B - Correct seat and use reviewed C3 clearance',
                'OPT-C': 'Option C - Reduce operating speed for containment', 'OPT-D': 'Option D - Use higher-temperature grease only'}

# Scenario attribute -> Windchill IBA internal name, type, unit.
IBAS = {
    'material': ('EIF_MATERIAL', 'String', ''), 'clearanceClass': ('EIF_CLEARANCE_CLASS', 'String', ''),
    'diameter': ('EIF_BORE_DIAMETER', 'Real', 'mm'), 'outerDiameter': ('EIF_OUTER_DIAMETER', 'Real', 'mm'),
    'width': ('EIF_WIDTH', 'Real', 'mm'), 'effectiveFrom': ('EIF_EFFECTIVE_FROM', 'Date', ''),
    'effectiveTo': ('EIF_EFFECTIVE_TO', 'Date', ''), 'nominalValue': ('EIF_NOMINAL', 'Real', 'mm'),
    'lowerLimit': ('EIF_LOWER_LIMIT', 'Real', 'mm'), 'upperLimit': ('EIF_UPPER_LIMIT', 'Real', 'mm'),
    'datum': ('EIF_DATUM', 'String', ''), 'measuredValue': ('EIF_MEASURED_VALUE', 'Real', 'mm'),
    'measuredAt': ('EIF_MEASURED_AT', 'Timestamp', ''), 'result': ('EIF_RESULT', 'String', ''),
    'limit': ('EIF_LIMIT', 'Real', ''), 'operator': ('EIF_LIMIT_OPERATOR', 'String', ''), 'unit': ('EIF_UNIT', 'String', ''),
    'temperature': ('EIF_TEMPERATURE', 'Real', 'degC'), 'vibration': ('EIF_VIBRATION', 'Real', 'mm/s RMS'),
    'speed': ('EIF_SPEED', 'Real', 'rpm'), 'testTime': ('EIF_TEST_TIME', 'Timestamp', ''),
    'observation': ('EIF_OBSERVATION', 'String', ''), 'estimatedIncrementalCost': ('EIF_INCREMENTAL_COST', 'Real', 'USD/unit'),
    'leadTime': ('EIF_LEAD_TIME', 'Integer', 'day'), 'ambientTemperature': ('EIF_AMBIENT_TEMPERATURE', 'Real', 'degC'),
    'radialLoad': ('EIF_RADIAL_LOAD', 'Real', 'N'), 'dutyCycle': ('EIF_DUTY_CYCLE', 'String', ''),
    'modelType': ('EIF_MODEL_TYPE', 'String', ''), 'operationNumber': ('EIF_OPERATION_NUMBER', 'String', ''),
    'station': ('EIF_STATION', 'String', ''), 'rule': ('EIF_RULE_TEXT', 'String', ''),
    'recommendation': ('EIF_RECOMMENDATION', 'String', ''), 'rationale': ('EIF_RATIONALE', 'String', ''),
    'objective': ('EIF_OBJECTIVE', 'String', ''), 'containment': ('EIF_CONTAINMENT', 'String', ''),
    'status': ('EIF_STATUS', 'String', ''), 'applicability': ('EIF_APPLICABILITY', 'String', ''),
    'lesson': ('EIF_LESSON', 'String', ''), 'geometryStatus': ('EIF_GEOMETRY_STATUS', 'String', ''),
    'toleranceBasis': ('EIF_TOLERANCE_BASIS', 'String', ''), 'evidenceOrigin': ('EIF_EVIDENCE_ORIGIN', 'String', ''),
}
ALWAYS = [('EIF_SOURCE_ID', 'String', '', 'Engineering ODS scenario record id; EIF matches Windchill objects on it'),
          ('EIF_DOC_CATEGORY', 'String', '', 'Document category in the scenario (Requirement, Test Report, ...)'),
          ('EIF_LOT_NUMBER', 'String', '', 'Production lot of an inspection or test'),
          ('EIF_DATA_ORIGIN', 'String', '', 'Always "Engineering ODS demo scenario (synthetic)"')]
ORIGIN = 'Engineering ODS demo scenario (synthetic)'


def props(record):
    return {k.rsplit('/', 1)[-1]: v['value'] for k, v in record.get('properties', {}).items()}


def local(uri):
    return uri.rsplit('/', 1)[-1]


def write(path, header, rows):
    with path.open('w', newline='', encoding='utf-8') as stream:
        writer = csv.writer(stream, quoting=csv.QUOTE_MINIMAL)
        writer.writerow(header)
        writer.writerows(rows)
    return len(rows)


def iba_columns(records):
    used = []
    for record in records:
        for key in props(record):
            if key in IBAS and IBAS[key][0] not in used:
                used.append(IBAS[key][0])
    return used


def iba_values(record, columns):
    values = {IBAS[k][0]: v for k, v in props(record).items() if k in IBAS}
    return [values.get(column, '') for column in columns]


def build(scenario_path: Path, out: Path) -> dict:
    data = json.loads(scenario_path.read_text(encoding='utf-8'))
    records = {r['id']: r for r in data['records']}
    links = [(l['from'], local(l['predicate']), l['to']) for l in data['links']]
    out.mkdir(parents=True, exist_ok=True)
    counts, identity = {}, []
    lot_of = {src: dst.replace('LOT-', '') for src, pred, dst in links if pred == 'belongsToLot'}

    def version(record_id):
        return props(records[record_id]).get('revision') or record_id.rsplit('-', 1)[-1]

    def doc_revision(record_id):
        return props(records[record_id]).get('revision') or DOC_REVISION.get(record_id, 'A')

    def doc_number(record_id):
        # Windchill keeps one number across revisions: CAD-SHAFT-B is CAD-SHAFT at version B.
        revision = props(records[record_id]).get('revision') or DOC_REVISION.get(record_id)
        return record_id[:-len(revision) - 1] if revision and record_id.endswith('-' + revision) else record_id

    # 01 parts (Design view, plus Manufacturing-view versions for MBOM)
    part_records = [records[i] for i in PARTS]
    ibas = iba_columns(part_records)
    header = ['number', 'name', 'version', 'iteration', 'view', 'typeName', 'partType', 'source', 'defaultUnit',
              'endItem', 'containerPath', 'folderPath', 'lifecycleTemplate', 'lifecycleState',
              'EIF_SOURCE_ID', 'EIF_DATA_ORIGIN'] + ibas
    rows = []
    for rid, part in PARTS.items():
        rows.append([part['number'], part['name'], version(rid), '1', 'Design', 'wt.part.WTPart', 'separable',
                     part['source'], 'ea', part.get('endItem', 'false'), SETTINGS['container'], SETTINGS['folders']['part'],
                     SETTINGS['lifecycle'], SETTINGS['state'], rid, ORIGIN] + iba_values(records[rid], ibas))
        identity.append([rid, 'wt.part.WTPart', part['number'], version(rid), 'Design', records[rid]['label']])
    for rid in MFG_PARTS:
        part = PARTS[rid]
        rows.append([part['number'], part['name'], version(rid), '1', 'Manufacturing', 'wt.part.WTPart', 'separable',
                     part['source'], 'ea', 'false', SETTINGS['container'], SETTINGS['folders']['mfg'],
                     SETTINGS['lifecycle'], SETTINGS['state'], rid, ORIGIN] + iba_values(records[rid], ibas))
    counts['01_parts.csv'] = write(out / '01_parts.csv', header, rows)

    # 02 design BOM (hasPart between parts)
    header = ['parentNumber', 'parentVersion', 'parentView', 'childNumber', 'quantity', 'unit', 'lineNumber', 'findNumber', 'EIF_LINK']
    rows, line = [], {}
    for src, pred, dst in links:
        if pred == 'hasPart' and src in PARTS and dst in PARTS:
            line[src] = line.get(src, 0) + 10
            rows.append([PARTS[src]['number'], version(src), 'Design', PARTS[dst]['number'], '1', 'ea',
                         str(line[src]), str(line[src] // 10), f'{src} hasPart {dst}'])
    counts['02_bom_design.csv'] = write(out / '02_bom_design.csv', header, rows)

    # 03 manufacturing BOM (assembly hasBOMLine -> line hasPart part)
    rows = []
    for src, pred, bom_line in links:
        if pred == 'hasBOMLine':
            for s2, p2, part in links:
                if s2 == bom_line and p2 == 'hasPart':
                    q = props(records[bom_line]).get('quantity', '1')
                    n = bom_line.rsplit('-', 1)[-1]
                    rows.append([PARTS[src]['number'], version(src), 'Manufacturing', PARTS[part]['number'], q, 'ea',
                                 str(int(n) * 10), n, f'{bom_line} ({records[bom_line]["label"]})'])
    counts['03_bom_manufacturing.csv'] = write(out / '03_bom_manufacturing.csv', header, rows)

    # 04 documents
    doc_records = [records[i] for i in DOC_CATEGORY]
    ibas = iba_columns(doc_records)
    header = ['number', 'name', 'version', 'iteration', 'typeName', 'docType', 'title', 'description', 'containerPath',
              'folderPath', 'lifecycleTemplate', 'lifecycleState', 'EIF_SOURCE_ID', 'EIF_DOC_CATEGORY', 'EIF_LOT_NUMBER',
              'EIF_DATA_ORIGIN'] + ibas
    rows = []
    for rid, (category, folder) in DOC_CATEGORY.items():
        record, p = records[rid], props(records[rid])
        name = OPTION_NAMES.get(rid, record['label'])
        description = p.get('finding') or p.get('description') or p.get('observation') or p.get('rule') or p.get('documentType', '')
        rows.append([doc_number(rid), name[:60], doc_revision(rid), '1', 'wt.doc.WTDocument', 'General', name, description,
                     SETTINGS['container'], SETTINGS['folders'][folder], SETTINGS['lifecycle'], SETTINGS['state'],
                     rid, category, lot_of.get(rid, ''), ORIGIN] + iba_values(record, ibas))
        identity.append([rid, 'wt.doc.WTDocument', doc_number(rid), doc_revision(rid), '', OPTION_NAMES.get(rid, record['label'])])
    counts['04_documents.csv'] = write(out / '04_documents.csv', header, rows)

    # 05 part-document links
    header = ['partNumber', 'partVersion', 'partView', 'documentNumber', 'linkType', 'EIF_LINK']
    rows = []
    describe = {'hasDocument', 'hasPMI', 'hasRequirement'}
    for src, pred, dst in links:
        if src in PARTS and dst in DOC_CATEGORY and pred in describe | {'hasMeasurement', 'hasTestResult'}:
            rows.append([PARTS[src]['number'], version(src), 'Design', doc_number(dst),
                         'Describe' if pred in describe else 'Reference', f'{src} {pred} {dst}'])
        elif src in DOC_CATEGORY and dst in PARTS and pred in {'proposedPart', 'produces'}:
            view = 'Manufacturing' if pred == 'produces' else 'Design'
            rows.append([PARTS[dst]['number'], version(dst), view, doc_number(src), 'Reference', f'{src} {pred} {dst}'])
        elif src in PARTS and dst in DOC_CATEGORY and pred == 'manufacturedBy':
            rows.append([PARTS[src]['number'], version(src), 'Manufacturing', doc_number(dst), 'Reference', f'{src} {pred} {dst}'])
        elif src in DOC_CATEGORY and dst in PARTS and pred == 'allocatedTo':
            rows.append([PARTS[dst]['number'], version(dst), 'Design', doc_number(src), 'Describe', f'{src} {pred} {dst}'])
    unique, seen_links = [], set()
    for row in rows:  # the same part-document pair can be recorded from both directions
        if tuple(row[:5]) not in seen_links:
            seen_links.add(tuple(row[:5]))
            unique.append(row)
    counts['05_part_document_links.csv'] = write(out / '05_part_document_links.csv', header, unique)

    # 06 document-document dependency links
    header = ['fromDocument', 'toDocument', 'linkType', 'comment', 'EIF_LINK']
    rows = []
    for src, pred, dst in links:
        if src in DOC_CATEGORY and dst in DOC_CATEGORY:
            rows.append([doc_number(src), doc_number(dst), 'wt.doc.WTDocumentDependencyLink', pred, f'{src} {pred} {dst}'])
    counts['06_document_links.csv'] = write(out / '06_document_links.csv', header, rows)

    # 07-09 change objects (investigation -> problem report, package -> change request, recommendation -> change notice)
    # EIF_STATUS stays empty: on change objects it is EIF's own enumeration (PENDING, FAILED, COMPLETED_...), written by
    # EIF. Loading scenario text there was invalid and showed as a stale status. Change objects load OPEN; moving the
    # change request to AI_PENDING starts the EIF impact agent (EIF_SOURCE_ID links it to investigation CHG-INV-031).
    inv, chg, dec = props(records['INV-2026-031']), props(records['CHG-INV-031']), props(records['DEC-2026-031'])
    header = ['number', 'name', 'typeName', 'description', 'category', 'priority', 'needDate', 'containerPath',
              'folderPath', 'lifecycleState', 'EIF_SOURCE_ID', 'EIF_STATUS', 'EIF_DATA_ORIGIN']
    rows = [['PR-2026-031', 'Bearing overheating investigation', 'wt.change2.WTChangeIssue',
             inv.get('finding', ''), 'Quality', 'High', data['assessment_date'], SETTINGS['container'],
             SETTINGS['folders']['change'], 'OPEN', 'INV-2026-031', '', ORIGIN]]
    counts['07_problem_reports.csv'] = write(out / '07_problem_reports.csv', header, rows)
    rows = [['CR-2026-031', 'Bearing corrective-action package', 'wt.change2.WTChangeRequest2',
             chg.get('proposedScope', ''), 'Quality Improvement', 'High', data['assessment_date'], SETTINGS['container'],
             SETTINGS['folders']['change'], 'OPEN', 'CHG-INV-031', '', ORIGIN]]
    counts['08_change_requests.csv'] = write(out / '08_change_requests.csv', header, rows)
    rows = [['CN-2026-031', 'Implement seat correction and C3 clearance (Option B)', 'wt.change2.WTChangeOrder2',
             dec.get('rationale', ''), 'Design Change', 'High', '', SETTINGS['container'], SETTINGS['folders']['change'],
             'OPEN', 'DEC-2026-031', '', ORIGIN]]
    counts['09_change_notices.csv'] = write(out / '09_change_notices.csv', header, rows)

    # 10 affected / resulting objects
    header = ['changeNumber', 'changeType', 'role', 'objectType', 'objectNumber', 'objectVersion', 'objectView', 'description', 'EIF_LINK']
    rows = []
    pr_affected = ['MTR-IM-1500-B', 'ASM-ROT-1500-B', 'SHAFT-1500-B', 'BRG-6206-CN-A']
    for rid in pr_affected:
        rows.append(['PR-2026-031', 'ProblemReport', 'Affected', 'WTPart', PARTS[rid]['number'], version(rid), 'Design',
                     'Lot 24-117 overheating and vibration', 'INV-2026-031 evidence scope'])
    for src, pred, dst in links:
        if src == 'CHG-INV-031' and pred == 'impacts':
            if dst in PARTS:
                rows.append(['CR-2026-031', 'ChangeRequest', 'Affected', 'WTPart', PARTS[dst]['number'], version(dst),
                             'Design', records[dst]['label'], f'CHG-INV-031 impacts {dst}'])
            else:
                rows.append(['CR-2026-031', 'ChangeRequest', 'Affected', 'WTDocument', doc_number(dst), doc_revision(dst),
                             '', records[dst]['label'], f'CHG-INV-031 impacts {dst}'])
    rows.append(['CN-2026-031', 'ChangeNotice', 'Affected', 'WTPart', 'SHAFT-1500', 'B', 'Design', 'Correct bearing seat machining', 'DEC-2026-031 recommends OPT-B'])
    rows.append(['CN-2026-031', 'ChangeNotice', 'Affected', 'WTPart', 'BRG-6206-CN', 'A', 'Design', 'Replaced by reviewed C3 clearance', 'OPT-B proposedPart BRG-6206-C3-B'])
    rows.append(['CN-2026-031', 'ChangeNotice', 'Resulting', 'WTPart', 'BRG-6206-C3', 'B', 'Design', 'Reviewed C3 clearance bearing', 'OPT-B proposedPart BRG-6206-C3-B'])
    counts['10_change_affected_objects.csv'] = write(out / '10_change_affected_objects.csv', header, rows)

    # 11 change process links and supporting documents
    header = ['fromNumber', 'fromType', 'toNumber', 'toType', 'linkType', 'EIF_LINK']
    rows = [['PR-2026-031', 'ProblemReport', 'CR-2026-031', 'ChangeRequest', 'FormalizedBy', 'INV-2026-031 -> CHG-INV-031'],
            ['CR-2026-031', 'ChangeRequest', 'CN-2026-031', 'ChangeNotice', 'AddressedBy', 'CHG-INV-031 traceTo DEC-2026-031']]
    for src, pred, dst in links:
        if src == 'INV-2026-031' and dst in DOC_CATEGORY:
            rows.append(['PR-2026-031', 'ProblemReport', doc_number(dst), 'WTDocument', 'Reference', f'INV-2026-031 {pred} {dst}'])
        if src == 'CHG-INV-031' and pred == 'traceTo':
            rows.append(['CR-2026-031', 'ChangeRequest', doc_number(dst), 'WTDocument', 'Reference', f'CHG-INV-031 {pred} {dst}'])
    counts['11_change_links.csv'] = write(out / '11_change_links.csv', header, rows)

    # 12 lots (reference data; lots are carried as EIF_LOT_NUMBER on inspections and tests)
    header = ['lotNumber', 'quantity', 'resourceType', 'inspections', 'tests', 'EIF_SOURCE_ID']
    rows = []
    for rid in ('LOT-24-117', 'LOT-24-118'):
        p = props(records[rid])
        rows.append([rid.replace('LOT-', ''), p.get('quantity', ''), p.get('resourceType', ''),
                     ';'.join(s for s, pr, d in links if d == rid and s.startswith('QIF')),
                     ';'.join(s for s, pr, d in links if d == rid and s.startswith('TEST')), rid])
    counts['12_lots.csv'] = write(out / '12_lots.csv', header, rows)

    # 13 attribute definitions (create before loading)
    header = ['internalName', 'dataType', 'unit', 'appliesTo', 'description']
    rows = [[n, t, u, 'WTPart, WTDocument, WTChangeIssue, WTChangeRequest2, WTChangeOrder2', d] for n, t, u, d in ALWAYS]
    seen = set()
    for key, (name, dtype, unit) in IBAS.items():
        if name not in seen:
            seen.add(name)
            rows.append([name, dtype, unit, 'WTPart, WTDocument', f'Scenario attribute "{key}"'])
    counts['00_attribute_definitions.csv'] = write(out / '00_attribute_definitions.csv', header, rows)

    # 14 EIF identity map
    identity += [['INV-2026-031', 'wt.change2.WTChangeIssue', 'PR-2026-031', '', '', records['INV-2026-031']['label']],
                 ['CHG-INV-031', 'wt.change2.WTChangeRequest2', 'CR-2026-031', '', '', records['CHG-INV-031']['label']],
                 ['DEC-2026-031', 'wt.change2.WTChangeOrder2', 'CN-2026-031', '', '', 'Implements the recommended option (demo)']]
    not_loaded = [r for r in records if r not in PARTS and r not in DOC_CATEGORY and r not in {'INV-2026-031', 'CHG-INV-031'}]
    for rid in not_loaded:
        identity.append([rid, 'not loaded', '', '', '', records[rid]['label'] + ' (carried as attributes or links)'])
    counts['13_eif_identity_map.csv'] = write(out / '13_eif_identity_map.csv',
                                              ['eifSourceId', 'windchillType', 'number', 'version', 'view', 'scenarioLabel'], identity)
    return counts


if __name__ == '__main__':
    source = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / 'scenario.json'
    target = Path(sys.argv[2]) if len(sys.argv) > 2 else HERE / 'generated' / 'windchill'
    for name, count in sorted(build(source, target).items()):
        print(f'{name}: {count} rows')
