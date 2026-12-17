"""Windchill changes, parts, BOM and CAPAs as a reporting source, and its analytics profile."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from rdflib import Graph, URIRef
from rdflib.namespace import RDF

from backend.data_pipeline_service.analytics_profiles import validate_profile
from backend.graph_service import windchill_snapshot as source

NOW = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
ID = 'windchill:20261218T100000Z'
W = source.NS
RECORDS = {'change_number': '10027', 'name': 'Outer race', 'state': 'AI_PENDING',
           'entities': [{'source_type': 'Part', 'source_id': 'ASM-1', 'attributes': {'name': 'Rotor', 'state': 'RELEASED'}},
                        {'source_type': 'Part', 'source_id': 'SHAFT-1', 'attributes': {'name': 'Shaft', 'state': 'RELEASED'}}],
           'relationships': [{'source_type': 'AffectedObject', 'source_id': '10027', 'target_id': 'SHAFT-1'},
                             {'source_type': 'PartUse', 'source_id': 'ASM-1', 'target_id': 'SHAFT-1'}]}
LATE = {**RECORDS, 'change_number': '10099'}
STATE = {'changes': {'10027': {'stage': 'attached', 'eif_change_request': 'CR-1'}},
         'process': {'CR:10027': {'kind': 'CR', 'number': '10027', 'owner': 'Site, Administrator', 'status': 'done'},
                     'CAPA:1': {'kind': 'CAPA', 'number': '1', 'state': 'Closure', 'status': 'failed', 'owner': 'Site, Administrator',
                                'checked_at': '2026-12-10T15:40:51Z'},
                     'CAPA:2': {'kind': 'CAPA', 'number': '2', 'state': 'Plan', 'checked_at': '2026-12-19T00:00:00Z'}}}


def loader():
    return ([({'captured_at': '2026-12-19T00:00:00Z'}, LATE),
             ({'captured_at': '2026-12-16T00:00:00Z'}, {**RECORDS, 'state': 'OPEN'}),
             ({'captured_at': '2026-12-15T00:00:00Z'}, {**RECORDS, 'state': 'NEW'})], STATE)


def graph():
    g = Graph()
    g.parse(data=source.windchill_snapshot(ID, loader=loader, now=NOW)['content'], format='nt')
    return g


def test_snapshot_holds_changes_parts_bom_and_capas_up_to_the_cutoff():
    g = graph()
    change, shaft, asm = (URIRef(W + x) for x in ('change:10027', 'part:SHAFT-1', 'part:ASM-1'))
    assert set(g.subjects(RDF.type, URIRef(W + 'Change'))) == {change}            # 10099 came after the cutoff
    assert str(g.value(change, URIRef(W + 'status'))) == 'OPEN'                    # newest event before the cutoff
    assert str(g.value(change, URIRef(W + 'received'))) == '2026-12-15'            # first received
    assert str(g.value(change, URIRef(W + 'eif_decision'))) == 'yes'
    assert (change, URIRef(W + 'affects'), shaft) in g and (asm, URIRef(W + 'uses_part'), shaft) in g
    assert {str(s) for s in g.subjects(RDF.type, URIRef(W + 'CAPA'))} == {W + 'capa:1'}
    assert (URIRef(W + 'Change'), None, None) in g


def test_invalid_requests_and_empty_sources_are_rejected():
    for identity, namespace, message in (('windchill:x', '', 'from the list'), (ID, 'urn:x', 'no namespace'),
                                         ('windchill:20991231T000000Z', '', 'future')):
        with pytest.raises(ValueError, match=message):
            source.windchill_snapshot(identity, namespace, loader=loader, now=NOW)
    with pytest.raises(ValueError, match='No Windchill records'):
        source.windchill_snapshot(ID, loader=lambda: ([], {}), now=NOW)


def test_profile_is_valid_and_uses_only_properties_the_snapshot_produces():
    path = Path(__file__).resolve().parents[2] / 'config/analytics-profiles/windchill-changes-quality.json'
    profile = json.loads(path.read_text(encoding='utf-8'))['profile']
    validate_profile(profile)
    produced = {str(p) for p in graph().predicates()}
    used = {k['where']['property_iri'] for k in profile['kpis'] if 'where' in k} | {m['property'] for m in profile['measures']} \
        | {r['property_iri'] for r in profile['relations']}
    assert used <= produced | {W + 'owned_by'}
    assert W + 'owned_by' in produced


def test_the_source_is_listed_with_the_other_reporting_sources():
    from backend.graph_service import analytics_snapshot
    assert analytics_snapshot.windchill_scopes()[0]['ontology_id'].startswith('windchill:')
