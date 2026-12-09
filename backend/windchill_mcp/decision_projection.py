"""Builds the CR-scoped decision projection (CEIM decision 1.0) from an EIF investigation.

The agent recommends a permanent correction only when an option addresses an occurrence-cause finding and an
escape-point finding, each with recorded verification evidence for the affected revisions and configuration
(data/ceim/ceim-decision-v1-shapes.ttl). This module states only what the investigation records: options that
fail a check address no finding, and a finding with no recorded evidence is left out, so the gate holds.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

DEC = 'https://depo.example.org/ceim/decision/1.0/'
SAFE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$')


def _iri(kind: str, value: str) -> str:
    return f'<urn:eif:{kind}:{quote(value, safe="")}>'


def build(investigation: dict[str, Any], change_request_iri: str) -> dict[str, str] | None:
    """{case_iri, option_iri, turtle}, or None when the investigation lacks what a projection needs."""
    case_id = (investigation.get('change_order') or {}).get('id') or ''
    configuration = investigation.get('configuration') or ''
    revisions = [item['id'] for item in investigation.get('affected_items') or [] if SAFE.match(str(item.get('id') or ''))]
    findings = investigation.get('findings') or {}
    selected = investigation.get('engine_choice')
    if not (SAFE.match(case_id) and SAFE.match(configuration) and revisions and selected):
        return None
    case, cfg, cr = _iri('case', case_id), _iri('configuration', configuration), f'<{change_request_iri}>'
    revision_iris = [_iri('revision', item) for item in revisions]
    lines = [f'@prefix d: <{DEC}> .']
    feasible = [o['id'] for o in investigation.get('options') or []
                if SAFE.match(str(o.get('id') or '')) and o.get('checks') and all(c.get('outcome') == 'PASS' for c in o['checks'])]
    options = [o['id'] for o in investigation.get('options') or [] if SAFE.match(str(o.get('id') or ''))]
    lines.append(f'{case} a d:PermanentCorrectionCase ; d:changeRequest {cr} ; d:configuration {cfg} ; '
                 f'd:affectedRevision {", ".join(revision_iris)} ; d:criterion {_iri("criterion", case_id + "-requirements")} ; '
                 f'd:option {", ".join(_iri("option", o) for o in options)} .')
    lines.append(f'{_iri("criterion", case_id + "-requirements")} a d:Criterion .')
    finding_iris = []
    for kind, label in (('occurrence_cause', 'OccurrenceCauseFinding'), ('escape_point', 'EscapePointFinding')):
        evidence = [e for e in findings.get(kind) or [] if SAFE.match(str(e))]
        if not evidence:
            continue
        finding = _iri('finding', f'{case_id}-{kind}')
        finding_iris.append(finding)
        lines.append(f'{finding} a d:{label} ; d:verificationEvidence {", ".join(_iri("evidence", e) for e in evidence)} .')
        for e in evidence:
            lines.append(f'{_iri("evidence", e)} a d:Evidence ; d:sourceRecord {_iri("record", e)} ; '
                         f'd:configuration {cfg} ; d:applicableRevision {", ".join(revision_iris)} .')
    for option in options:
        addresses = f' ; d:addressesFinding {", ".join(finding_iris)}' if option in feasible and finding_iris else ''
        lines.append(f'{_iri("option", option)} a d:Option{addresses} .')
    return {'case_iri': _iri('case', case_id)[1:-1], 'option_iri': _iri('option', selected)[1:-1],
            'turtle': '\n'.join(lines) + '\n'}
