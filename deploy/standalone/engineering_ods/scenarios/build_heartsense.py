"""Builds heartsense-enclosure.json: the second authored Engineering ODS scenario (demo data, not customer facts).

HeartSense ECG Monitor (Windchill HS-100000): the rear assembly cracks at the 4-40 mount-screw bosses. The case is linked
to Windchill change 00009 "Housing crack" and uses the Windchill part numbers, so the change workspace, the impact
analysis and the recommendation all resolve to the same objects. Same record and link vocabulary as scenario.json.

    python deploy/standalone/engineering_ods/scenarios/build_heartsense.py
"""
from __future__ import annotations

import json
from pathlib import Path

CEIM = 'https://depo.example.org/ceim/0.1/'
VOC = 'https://example.org/nexus/engineering-ods/vocabulary/v1/'
XSD = 'http://www.w3.org/2001/XMLSchema#'
CEIM_PREDICATES = {'hasPart', 'impacts', 'traceTo'}
ORIGIN = 'Engineering ODS scenario (HeartSense enclosure demo)'

records: list[dict] = []
links: list[dict] = []


def rec(rid, cls, label, kind='current', **props):
    props.setdefault('dataOrigin', ORIGIN)
    props.setdefault('engineeringApproved', 'false')
    out = {}
    for key, value in props.items():
        datatype = 'boolean' if key == 'engineeringApproved' else 'string'
        out[VOC + key] = {'value': str(value), 'datatype': XSD + datatype, 'language': ''}
    records.append({'id': rid, 'label': label, 'classes': [CEIM + cls], 'record_kind': kind, 'properties': out})


def link(frm, predicate, to):
    links.append({'from': frm, 'predicate': (CEIM if predicate in CEIM_PREDICATES else VOC) + predicate, 'to': to})


# Product structure (Windchill part numbers; HS-120000-B and the insert are proposed parts only)
rec('HS-100000', 'ProductRevision', 'HeartSense ECG Monitor - Top Assembly revision A', partNumber='HS-100000', revision='A',
    effectiveFrom='2026-10-01', effectiveTo='2027-03-31', windchillPart='HS-100000')
rec('HS-101000', 'Assembly', 'HeartSense Final Assembly revision A', partNumber='HS-101000', revision='A', windchillPart='HS-101000')
rec('HS-102000', 'Assembly', 'Enclosure Assembly revision A', partNumber='HS-102000', revision='A', windchillPart='HS-102000')
rec('HS-110000', 'Part', 'Front Assembly revision A', partNumber='HS-110000', revision='A', material='PC/ABS', windchillPart='HS-110000')
rec('HS-120000', 'Part', 'Rear Assembly revision A (PC/ABS housing)', partNumber='HS-120000', revision='A', material='PC/ABS',
    bossWall='1.50', bossWall_unit='mm', windchillPart='HS-120000')
rec('HS-120000-B', 'Part', 'Rear Assembly revision B (PC/ABS, controlled boss process)', partNumber='HS-120000', revision='B', material='PC/ABS')
rec('HS-120000-PC', 'Part', 'Rear Assembly in glass-filled PC (new tool)', partNumber='HS-120000-PC', revision='A', material='PC GF10')
rec('HS-400006', 'Part', '4-40 Mount Screw 0.50', partNumber='HS-400006', revision='A', windchillPart='HS-400006')
rec('HS-400003', 'Part', 'M3 Screw', partNumber='HS-400003', revision='A', windchillPart='HS-400003')
rec('HS-INSERT-440', 'Part', '4-40 brass heat-set insert', partNumber='HS-INSERT-440', revision='A', material='Brass')
for parent, child in (('HS-100000', 'HS-101000'), ('HS-101000', 'HS-102000'), ('HS-102000', 'HS-110000'),
                      ('HS-102000', 'HS-120000'), ('HS-102000', 'HS-400006')):
    link(parent, 'hasPart', child)
rec('CFG-HS100000-A', 'Configuration', 'HeartSense HS-100000 revision A investigation baseline', assessmentDate='2026-12-08',
    effectiveFrom='2026-10-01', effectiveTo='2027-03-31')
link('CFG-HS100000-A', 'contains', 'HS-100000')

# Manufacturing
rec('OP-MOLD-010', 'Process', 'Mould rear housing (resin dried 4 h at 100 degC)', operationNumber='OP-MOLD-010', revision='A', station='IM-04')
rec('OP-ASSY-040', 'Process', 'Fasten rear housing to front assembly (4x 4-40 screws)', operationNumber='OP-ASSY-040', revision='A',
    station='A-02', torqueSpec='0.50-0.60 N.m')
link('OP-MOLD-010', 'produces', 'HS-120000')
link('OP-ASSY-040', 'produces', 'HS-102000')
link('HS-120000', 'manufacturedBy', 'OP-MOLD-010')
rec('LOT-26-117', 'Resource', 'Rear housing moulding lot 26-117', quantity='400', resourceType='Production lot')
rec('LOT-26-118', 'Resource', 'Rear housing moulding lot 26-118', quantity='400', resourceType='Production lot',
    note='Resin dryer alarm logged; drying time 1.5 h')

# Requirements on the enclosure (checked against option validations by unit)
rec('REQ-HS-DROP-001', 'Requirement', 'Enclosure shall survive a 1.2 m drop onto concrete without cracking', limit='1.2', operator='>=', unit='m')
rec('REQ-HS-CRACK-001', 'Requirement', 'Boss crack rate after 72 h torque hold shall not exceed 0 %', limit='0', operator='<=', unit='%')
rec('REQ-HS-WALL-001', 'Requirement', 'Screw-boss wall shall be at least 1.40 mm', limit='1.40', operator='>=', unit='mm')
rec('REQ-HS-LEAD-001', 'Requirement', 'Field fix shall be available within 30 days', limit='30', operator='<=', unit='day')
for req in ('REQ-HS-DROP-001', 'REQ-HS-CRACK-001', 'REQ-HS-WALL-001', 'REQ-HS-LEAD-001'):
    link('HS-102000', 'hasRequirement', req)

# Characteristic and inspections
rec('PMI-HS-BOSS-WALL', 'PMIAnnotation', 'Rear housing screw-boss wall thickness', nominalValue='1.50', lowerLimit='1.40',
    upperLimit='1.60', unit='mm', datum='B', toleranceBasis='Scenario explicit limits')
link('HS-120000', 'hasPMI', 'PMI-HS-BOSS-WALL')
rec('QIF-HS-118-001', 'QualityMeasurement', 'QIF-HS-118-001 boss wall inspection, lot 26-118', measuredValue='1.18', nominalValue='1.50',
    lowerLimit='1.40', upperLimit='1.60', unit='mm', result='Out of tolerance', measuredAt='2026-12-05T09:30:00Z',
    recordFormat='QIF-aligned ODS measurement; not an original QIF file')
rec('QIF-HS-117-001', 'QualityMeasurement', 'QIF-HS-117-001 boss wall inspection, lot 26-117', measuredValue='1.49', nominalValue='1.50',
    lowerLimit='1.40', upperLimit='1.60', unit='mm', result='Conforming', measuredAt='2026-12-05T09:45:00Z',
    recordFormat='QIF-aligned ODS measurement; not an original QIF file')
for qif, lot in (('QIF-HS-118-001', 'LOT-26-118'), ('QIF-HS-117-001', 'LOT-26-117')):
    link(qif, 'measuresCharacteristic', 'PMI-HS-BOSS-WALL')
    link(qif, 'belongsToLot', lot)
    link('HS-120000', 'hasMeasurement', qif)
rec('TEST-HS-118-DROP', 'Test', 'Lot 26-118 drop and torque-hold test', observation='Cracks at 3 of 10 bosses after 72 h torque hold',
    dropHeight='0.8', dropHeight_unit='m', crackRate='30', crackRate_unit='%', assemblyTorque='0.85', assemblyTorque_unit='N.m',
    testTime='2026-12-06T14:00:00Z')
rec('TEST-HS-117-DROP', 'Test', 'Comparison lot 26-117 drop and torque-hold test', observation='No cracks',
    dropHeight='1.2', dropHeight_unit='m', crackRate='0', crackRate_unit='%', assemblyTorque='0.55', assemblyTorque_unit='N.m')
link('TEST-HS-118-DROP', 'belongsToLot', 'LOT-26-118')
link('TEST-HS-117-DROP', 'belongsToLot', 'LOT-26-117')
rec('INSP-PLAN-HS-020', 'Document', 'Final inspection plan HS-102000 (cosmetic and fit only)', documentType='Inspection plan',
    finding='Boss wall thickness and assembly torque are not checked at final inspection, so lot 26-118 shipped')

# History (organisational memory)
rec('8D-2023-044', 'Document', 'Previous enclosure boss-crack investigation (monitor generation 1)', kind='historical',
    documentType='Reviewed scenario investigation', lesson='Resin drying control plus torque-limited drivers resolved the earlier boss cracks',
    applicability='Same PC/ABS housing family and 4-40 fasteners; verify wall thickness and tool revision', memoryType='Long-term episodic evidence')
HISTORY = {'A': ('Change to glass-filled PC', 'Not selected: new tool and 6-week validation'),
           'B': ('Control resin drying and assembly torque', 'Selected in the historical case; applicability must be rechecked'),
           'C': ('Switch to M3 thread-forming screw', 'Rejected: higher hoop stress in the boss'),
           'D': ('Add brass heat-set inserts', 'Deferred: cost, kept as fallback')}
for key, (title, status) in HISTORY.items():
    rid = f'8D-2023-044-OPT-{key}'
    rec(rid, 'Document', f'Past option {key} - {title}', kind='historical', description=title, status=status,
        documentType='Historical corrective-action option', memoryType='Long-term option evidence',
        applicability='Housing family; check current material, tool revision and validation evidence')
    link('8D-2023-044', 'considersAlternative', rid)

# Investigation, options and decision
rec('INV-2026-045', 'Document', 'Rear housing boss-crack investigation', documentType='Investigation',
    finding='Under-dried PC/ABS in lot 26-118 (thin, brittle bosses at 1.18 mm) combined with over-torque at OP-ASSY-040 (0.85 N.m vs 0.50-0.60) cracks the screw bosses',
    rootCauseStatus='Hypothesis supported by scenario evidence; confirm by controlled moulding trial')
link('INV-2026-045', 'hasEvidence', 'QIF-HS-118-001')
link('INV-2026-045', 'hasEvidence', 'TEST-HS-118-DROP')
link('INV-2026-045', 'comparedWith', 'TEST-HS-117-DROP')
link('INV-2026-045', 'hasEscapePointEvidence', 'INSP-PLAN-HS-020')
link('INV-2026-045', 'recallsInvestigation', '8D-2023-044')
rec('RULE-HS-BOSS-001', 'Document', 'Boss design and fastening review rule', documentType='Design review rule', memoryType='Procedural evidence',
    rule='Correct the moulding and fastening process before changing material or adding inserts')
link('INV-2026-045', 'appliesRule', 'RULE-HS-BOSS-001')

OPTIONS = {  # key: (title, cost, lead time, proposed part, validation values)
    'A': ('Change rear housing to glass-filled PC (new tool)', 1.60, 42, 'HS-120000-PC', {'dropHeight': 1.5, 'crackRate': 0, 'bossWall': 1.50, 'leadTime': 42}),
    'B': ('Control resin drying and use torque-limited drivers at 0.55 N.m', 0.35, 7, 'HS-120000-B', {'dropHeight': 1.3, 'crackRate': 0, 'bossWall': 1.48, 'leadTime': 7}),
    'C': ('Switch to M3 thread-forming screw', 0.05, 5, 'HS-400003', {'dropHeight': 1.0, 'crackRate': 20, 'bossWall': 1.18, 'leadTime': 5}),
    'D': ('Add brass heat-set inserts in the bosses', 0.90, 21, 'HS-INSERT-440', {'dropHeight': 1.4, 'crackRate': 0, 'bossWall': 1.48, 'leadTime': 21}),
}
UNITS = {'dropHeight': 'm', 'crackRate': '%', 'bossWall': 'mm', 'leadTime': 'day'}
for key, (title, cost, lead, part, values) in OPTIONS.items():
    oid, vid = f'OPT-HS-{key}', f'VALIDATE-HS-{key}'
    rec(oid, 'Document', f'Option {key} - {title}', documentType='Decision alternative', description=title,
        estimatedIncrementalCost=f'{cost:.2f}', cost_unit='USD/unit', leadTime=str(lead), leadTime_unit='day')
    rec(vid, 'Test', f'Option {key} controlled scenario test', **{k: v for name, value in values.items()
                                                                  for k, v in ((name, value), (f'{name}_unit', UNITS[name]))})
    link('INV-2026-045', 'considersAlternative', oid)
    link(oid, 'verifiedBy', vid)
    link(oid, 'proposedPart', part)
    link(oid, 'derivedFrom', f'8D-2023-044-OPT-{key}')

rec('DEC-2026-045', 'Document', 'Recommend resin drying control and torque-limited fastening', documentType='Decision recommendation',
    recommendation='B', objective='Minimize incremental cost among alternatives satisfying every recorded constraint',
    rationale='Only B and D meet drop, crack, wall and lead-time requirements; B is the lower cost',
    containment='Quarantine lot 26-118 and 100 % torque audit at OP-ASSY-040 until B is released', status='Recommended; not approved')
link('DEC-2026-045', 'basedOn', 'INV-2026-045')
link('DEC-2026-045', 'recommendsAlternative', 'OPT-HS-B')
rec('LESSON-2026-045', 'Document', 'Pending enclosure boss-crack lesson', documentType='Lesson proposal', memoryType='Proposed long-term memory',
    status='Awaiting reviewed decision and measured post-release outcome')
link('LESSON-2026-045', 'derivedFrom', 'DEC-2026-045')

rec('CHG-INV-045', 'Change', 'Enclosure boss-crack corrective-action package', windchillChange='00009', status='Open',
    proposedScope='Rear housing moulding (drying), assembly torque control and boss inspection', implementationStatus='Not implemented')
for target in ('HS-120000', 'HS-400006', 'OP-MOLD-010', 'OP-ASSY-040'):
    link('CHG-INV-045', 'impacts', target)
link('CHG-INV-045', 'traceTo', 'DEC-2026-045')
rec('CTX-INV-045', 'Configuration', 'Active enclosure investigation context', asOf='2026-12-08', selectedLot='26-118',
    selectedProduct='HS-100000', memoryType='Contextual selection')
link('CTX-INV-045', 'contains', 'CFG-HS100000-A')
link('CTX-INV-045', 'contains', 'INV-2026-045')

if __name__ == '__main__':
    target = Path(__file__).with_name('heartsense-enclosure.json')
    target.write_text(json.dumps({'schema_version': 1, 'description': 'Authored Engineering ODS scenario (HeartSense enclosure). Not customer incident facts.',
                                  'history_date': '2023-06-12', 'assessment_date': '2026-12-08',
                                  'records': records, 'links': links}, indent=1), encoding='utf-8')
    print(f'{target.name}: {len(records)} records, {len(links)} links')
