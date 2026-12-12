from backend.graph_service import explorer_search
from backend.graph_service.business_types import include_canonical_business_types


def test_reviewed_imported_record_is_a_business_record_whatever_its_type():
    query = include_canonical_business_types('MATCH (seed) WHERE any(label IN labels(seed) WHERE label IN $instance_node_labels) RETURN seed')
    rule = 'seed.import_row_key IS NOT NULL AND EXISTS { (seed)-[:SEMANTICALLY_MAPPED_TO]->() }'
    assert rule in query
    assert rule.replace('seed', 'n') in explorer_search.eligible('n')
    # Schema terms stay out of an instances-only search.
    assert 'NOT $instances_only OR (NOT (n:OntologyClass' in explorer_search.eligible('n')


def test_result_filter_keeps_imported_records_and_drops_schema_and_carriers():
    from backend.Services.graph_view_service import GraphViewService
    imported = {'import_id': 'i', 'import_row_key': 'D-1', 'name': 'Case'}
    keep = GraphViewService._is_individual_node
    assert keep({'labels': ['DecisionCase'], 'properties': imported})
    assert not keep({'labels': ['OntologyClass'], 'properties': imported})
    assert not keep({'labels': ['DecisionCase'], 'properties': {**imported, 'semantic_role': 'relationship'}})
    assert not keep({'labels': ['DecisionCase'], 'properties': {'name': 'Case'}})
