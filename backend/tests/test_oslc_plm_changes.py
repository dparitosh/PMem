from rdflib import URIRef
from rdflib.namespace import RDF

from backend.oslc_service import change_control, plm_changes
from backend.oslc_service.representation import rdf_graph

CONTENT = {'change_number': '10027', 'name': 'Outer race micro slip', 'state': 'AI_PENDING',
           'entities': [], 'relationships': [
               {'source_type': 'AffectedObject', 'source_id': '10027', 'target_id': 'SHAFT-1500'},
               {'source_type': 'AffectedObject', 'source_id': '10027', 'target_id': 'ASM-ROT-1500'},
               {'source_type': 'PartUse', 'source_id': 'a', 'target_id': 'b'}]}
EVENT = {'event_id': 'plm-abc', 'standard': 'windchill', 'status': 'reconciled', 'artifact_id': 'sha256:' + 'a' * 64,
         'reconciliation_id': 'reconcile-1', 'captured_at': '2026-12-15T15:19:50+00:00', 'source_id': 'windchill-prod'}
CM = 'http://open-services.net/ns/cm#'


def test_a_windchill_change_is_a_change_request_in_its_ontology_domain():
    record = plm_changes.normalize(EVENT, read=lambda _: CONTENT)
    assert record['type'] == 'oslc_cm:ChangeRequest' and record['read_only'] is True
    assert record['evidence']['affected_parts'] == ['ASM-ROT-1500', 'SHAFT-1500'] and record['evidence']['bom_lines'] == 1
    record['uri'] = 'http://127.0.0.1:8015/oslc/change-control/records/plm_changes/plm-abc'
    graph = rdf_graph(record)
    subject = URIRef(record['uri'])
    assert (subject, RDF.type, URIRef(CM + 'ChangeRequest')) in graph
    assert (subject, RDF.type, URIRef('http://IAE-depo.com/windchill-odata#ChangeRequest')) in graph
    assert any(p == URIRef(CM + 'relatedChangeRequest') for p, _ in graph.predicate_objects(subject))


def test_other_sources_and_unreadable_content_are_not_shown_as_windchill_changes():
    assert plm_changes.normalize({**EVENT, 'standard': 'teamcenter'}, read=lambda _: CONTENT) is None

    def broken(_):
        raise ValueError('artifact_id was not found')
    assert plm_changes.normalize(EVENT, read=broken) is None


def test_change_control_lists_windchill_changes_as_their_own_source():
    assert change_control.SOURCES['plm_changes'][0] == 'speed_path_events'
