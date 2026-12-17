"""The ontology stack places each registered ontology in one layer and shows one current version per family."""
from backend.ontology_service import stack


def _o(prefix, status, created, name=None):
    return {'ontology_id': prefix + '-id', 'prefix': prefix, 'ontology_name': name or prefix, 'lifecycle_status': status, 'created_at': created}


def test_the_shipped_config_is_valid_and_has_four_layers():
    config = stack.load_config()
    assert [l['number'] for l in config['layers']] == [1, 2, 3, 4]


def test_ontologies_are_placed_by_layer_with_the_approved_version_current():
    rows = [_o('ceim_decision', 'approved', '2026-12-01'), _o('ceim_decision_1_1', 'approved', '2026-12-10'),
            _o('windchill_ap242_product_alignment_ab12cd34ef', 'draft', '2026-12-12'),
            _o('engineering_memory_ods_20261208', 'in_review', '2026-12-09'), _o('engineering_memory_ods_20261208', 'approved', '2026-12-08'),
            _o('engineering_memory_ods', 'approved', '2026-12-01'), _o('something_else', 'draft', '2026-12-01')]
    result = stack.build(rows, {'version': '4.2', 'modules': [{'name': 'DIN EN 61360 property model', 'version': '2.0.4'}]})
    layers = {l['id']: l for l in result['layers']}
    assert [o['name'] for o in layers['foundation']['ontologies']][1] == 'DIN EN 61360 property model'
    business = {o['family']: o for o in layers['business']['ontologies']}
    assert business['Decision ontology']['prefix'] == 'ceim_decision_1_1' and len(business['Decision ontology']['history']) == 1
    follow = business['Engineering ODS - follow-up investigation']
    assert follow['status'] == 'approved' and follow['history'][0]['status'] == 'in_review'   # approved beats newer in review
    assert business['Engineering ODS - historical decisions']['prefix'] == 'engineering_memory_ods'
    assert layers['standards']['ontologies'][0]['family'] == 'Windchill to AP242 product alignment'
    assert any(s['name'] == 'QIF' for s in layers['standards']['not_registered'])
    assert [o['prefix'] for o in result['not_placed']] == ['something_else']   # never hidden


def test_a_rule_naming_an_unknown_layer_is_refused(tmp_path):
    import json, pytest
    path = tmp_path / 'stack.json'
    path.write_text(json.dumps({'layers': [{'id': 'business'}], 'rules': [{'layer': 'nope', 'family': 'x', 'match': 'x'}]}), encoding='utf-8')
    with pytest.raises(ValueError):
        stack.load_config(path)
