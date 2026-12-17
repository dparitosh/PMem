"""Windchill changes and parts as OSLC resources: one per change (O1), parts and BOM (O2), report and outcome links (O4),
TRS membership (O5)."""
from rdflib import URIRef
from rdflib.namespace import RDF

from backend.oslc_service import change_control, plm_changes
from backend.oslc_service.representation import rdf_graph

CM = 'http://open-services.net/ns/cm#'
AM = 'http://open-services.net/ns/am#'
DCT = 'http://purl.org/dc/terms/references'


def _content(state, extra_parts=()):
    return {'change_number': '10027', 'name': 'Outer race micro slip', 'state': state,
            'entities': [{'source_type': 'ChangeRequest', 'source_id': '10027', 'attributes': {'state': state}},
                         {'source_type': 'Part', 'source_id': 'ASM-ROT-1500', 'attributes': {'name': 'Rotor Bearing Assembly', 'revision': 'C.1', 'state': 'RELEASED', 'view': 'Design'}},
                         {'source_type': 'Part', 'source_id': 'SHAFT-1500', 'attributes': {'name': 'Rotor Shaft', 'revision': 'B', 'state': 'RELEASED'}},
                         *extra_parts],
            'relationships': [{'source_type': 'AffectedObject', 'source_id': '10027', 'target_id': 'SHAFT-1500'},
                              {'source_type': 'AffectedObject', 'source_id': '10027', 'target_id': 'ASM-ROT-1500'},
                              {'source_type': 'PartUse', 'source_id': 'ASM-ROT-1500', 'target_id': 'SHAFT-1500'}]}


ARTIFACTS = {'old': _content('AI_PENDING'), 'new': _content('RESOLVED'),
             'other': {'change_number': '10023', 'name': 'Seat rework', 'state': 'OPEN', 'entities': [],
                       'relationships': [{'source_type': 'AffectedObject', 'source_id': '10023', 'target_id': 'SHAFT-1500'}]}}
ROWS = [{'event_id': 'plm-new', 'standard': 'windchill', 'status': 'reconciled', 'artifact_id': 'new', 'reconciliation_id': 'rec-2',
         'captured_at': '2026-12-16T10:00:00+00:00'},
        {'event_id': 'plm-old', 'standard': 'windchill', 'status': 'reconciled', 'artifact_id': 'old', 'reconciliation_id': 'rec-1',
         'captured_at': '2026-12-15T10:00:00+00:00'},
        {'event_id': 'plm-other', 'standard': 'windchill', 'status': 'received', 'artifact_id': 'other', 'captured_at': '2026-12-14T10:00:00+00:00'},
        {'event_id': 'plm-tc', 'standard': 'teamcenter', 'status': 'received', 'artifact_id': 'new', 'captured_at': '2026-12-17T10:00:00+00:00'},
        {'event_id': 'plm-broken', 'standard': 'windchill', 'status': 'received', 'artifact_id': 'missing', 'captured_at': '2026-12-13T10:00:00+00:00'}]


def read(artifact_id):
    if artifact_id not in ARTIFACTS:
        raise ValueError('artifact not found')
    return ARTIFACTS[artifact_id]


class Registry:
    def page(self, *, limit, offset, **_):
        return len(ROWS), ROWS[offset:offset + limit]


def test_o1_one_change_request_per_change_with_its_events_as_history():
    built = plm_changes.changes(ROWS, read)
    assert sorted(built) == ['10023', '10027']           # five events, two changes; other standards and unreadable skipped
    change = built['10027']
    assert change['change_state'] == 'RESOLVED'          # the newest event wins
    assert [e['event_id'] for e in change['evidence']['received_events']] == ['plm-new', 'plm-old']
    assert change['type'] == 'oslc_cm:ChangeRequest' and change['read_only'] is True and change['evidence']['bom_lines'] == 1


def test_o2_parts_are_asset_resources_with_their_bom_and_changes():
    built = plm_changes.parts(ROWS, read)
    assert sorted(built) == ['ASM-ROT-1500', 'SHAFT-1500']
    shaft = built['SHAFT-1500']
    assert shaft['type'] == 'oslc_am:Resource' and shaft['evidence']['used_by'] == ['ASM-ROT-1500']
    assert shaft['evidence']['changes'] == ['10023', '10027']
    shaft['uri'] = plm_changes.part_uri('SHAFT-1500')
    graph = rdf_graph(shaft)
    subject = URIRef(shaft['uri'])
    assert (subject, RDF.type, URIRef(AM + 'Resource')) in graph
    assert (subject, URIRef(plm_changes.WC + 'usedBy'), URIRef(plm_changes.part_uri('ASM-ROT-1500'))) in graph
    assert (subject, URIRef(DCT), URIRef(plm_changes.change_uri('10027'))) in graph


def test_o4_a_change_links_its_parts_evidence_outcome_and_learning_report():
    change = plm_changes.changes(ROWS, read)['10027']
    change['uri'] = plm_changes.change_uri('10027')
    graph = rdf_graph(change)
    subject = URIRef(change['uri'])
    assert (subject, RDF.type, URIRef(CM + 'ChangeRequest')) in graph
    assert (subject, RDF.type, URIRef('http://IAE-depo.com/windchill-odata#ChangeRequest')) in graph
    assert (subject, URIRef(DCT), URIRef(plm_changes.part_uri('SHAFT-1500'))) in graph
    targets = {str(o) for o in graph.objects(subject, URIRef(plm_changes.SEE_ALSO))}
    assert any(t.endswith('/change-intelligence/changes/10027') for t in targets)
    assert any(t.endswith('/change-intelligence/summary/CR/10027') for t in targets)
    evidence = [str(o) for o in graph.objects(subject, URIRef(CM + 'relatedChangeRequest'))]
    assert len(evidence) == 1 and '/events/plm-new/decision-evidence' in evidence[0]


def test_change_control_pages_and_finds_the_grouped_resources(monkeypatch):
    monkeypatch.setattr(plm_changes, '_content', read)
    total, page, unreadable = plm_changes.page('plm_changes', Registry(), 1, 0, read=read)
    assert total == 2 and [r['identifier'] for r in page] == ['10027'] and unreadable == 1
    assert plm_changes.get('plm_parts', 'SHAFT-1500', Registry(), read=read)['identifier'] == 'SHAFT-1500'
    assert change_control.normalize('plm_parts', page[0]) is None    # a change is not shown as a part
    assert change_control.SOURCES['plm_parts'][0] == change_control.SOURCES['plm_changes'][0] == 'speed_path_events'


def test_o5_every_change_and_part_is_a_trs_member(monkeypatch):
    monkeypatch.setattr(plm_changes, '_content', read)
    uris = [m['resource_uri'] for m in plm_changes.trs_members(Registry(), read=read)]
    assert plm_changes.change_uri('10027') in uris and plm_changes.part_uri('SHAFT-1500') in uris and len(uris) == 4


def test_event_reads_are_bounded(monkeypatch):
    monkeypatch.setenv('OSLC_PLM_MAX_EVENTS', '2')
    assert len(plm_changes.events(Registry())) == 2
    monkeypatch.setenv('OSLC_PLM_MAX_EVENTS', 'x')
    assert plm_changes.max_events() == 5000


def test_change_control_dossier_accepts_windchill_resources():
    from backend.oslc_service.change_dossier import build_dossier
    for kind, resource in (('plm_changes', plm_changes.changes(ROWS, read)['10027']), ('plm_parts', plm_changes.parts(ROWS, read)['SHAFT-1500'])):
        dossier = build_dossier(kind, resource, resource, 'http://x/' + kind)
        assert dossier['read_only'] is True and dossier['policy_assessment'] is None


def test_events_saved_in_the_older_formats_are_read():
    raw = {'Number': '00004', 'Name': 'Old', 'State': {'Value': 'OPEN'}}
    only_entities = {'entities': [{'source_type': 'ChangeRequest', 'source_id': '00009', 'attributes': {'name': 'Early', 'state': 'OPEN'}}],
                     'relationships': []}
    assert plm_changes._upgrade(raw)['change_number'] == '00004' and plm_changes._upgrade(raw)['state'] == 'OPEN'
    assert plm_changes._upgrade(only_entities)['change_number'] == '00009'
    assert plm_changes._upgrade({'entities': []}) is None
