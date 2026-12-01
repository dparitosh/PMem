"""Profile-driven analytics: ontology classes mapped to OSLC types, no fixed PLM roles."""
import copy
import json
from decimal import Decimal
from pathlib import Path

import pytest

from backend.data_pipeline_service.analytics_models import validate_definition
from backend.data_pipeline_service.analytics_profiles import OSLC_RESOURCE_TYPES, validate_profile, verify_against_dataset
from backend.data_pipeline_service.business_mart import _kpi_value

BEARING = json.loads(Path('config/analytics-profiles/engineering-decision-bearing.json').read_text(encoding='utf-8'))


def definition():
    return {'scope': BEARING['scope'], 'profile': copy.deepcopy(BEARING['profile'])}


def test_bearing_profile_is_valid_and_every_dimension_maps_to_oslc():
    value = validate_definition(definition())
    roles = {d['role'] for d in value['profile']['dimensions']}
    assert roles == {'option', 'evaluation', 'requirement', 'change'}
    assert all(d['oslc_resource_type'] in OSLC_RESOURCE_TYPES for d in value['profile']['dimensions'])


def test_roles_are_not_limited_to_product_part_requirement_process():
    value = definition()
    value['profile']['dimensions'].append({'role': 'rail_asset', 'class_iri': 'https://example.org/rail#Asset',
                                           'oslc_resource_type': 'http://open-services.net/ns/am#Resource'})
    validate_definition(value)


@pytest.mark.parametrize('mutate, message', [
    (lambda p: p['dimensions'][0].update(oslc_resource_type='http://example.org/NotOslc'), 'OSLC resource type'),
    (lambda p: p['dimensions'][0].pop('oslc_resource_type'), 'OSLC resource type'),
    (lambda p: p['dimensions'][1].update(role='option'), 'unique'),
    (lambda p: p['relations'][0].update(to_role='unknown'), 'declared dimension roles'),
    (lambda p: p['measures'][0].pop('unit'), 'unit'),
    (lambda p: p['kpis'][2].update(measure='Not a measure'), 'declared measure'),
    (lambda p: p['kpis'].append({'name': 'Bad', 'op': 'median', 'measure': 'Vibration'}), 'KPI formula'),
    (lambda p: p['kpis'].append({'name': 'SQL', 'op': 'within_limit', 'measure': 'Vibration', 'comparator': '; DROP', 'limit': 1}), 'comparator'),
])
def test_invalid_profiles_are_rejected(mutate, message):
    value = definition()
    mutate(value['profile'])
    with pytest.raises(ValueError, match=message):
        validate_definition(value)


def test_profile_definition_rejects_legacy_keys_mixed_in():
    value = definition()
    value['business_model'] = {'product_class': 'x', 'part_class': 'y'}
    with pytest.raises(ValueError, match='only profile and scope'):
        validate_definition(value)


def test_legacy_plm_definition_still_validates():
    legacy = {'scope': 'Reviewed product revision scope for the test', 'business_model': {'product_class': 'urn:p', 'part_class': 'urn:q'}, 'kpis': []}
    assert validate_definition(legacy) is legacy


def test_kpi_formulas():
    series = [Decimal('70'), Decimal('85'), Decimal('92')]
    assert _kpi_value('maximum', series) == Decimal('92')
    assert _kpi_value('minimum', series) == Decimal('70')
    assert _kpi_value('average', series) == Decimal('247') / 3
    assert _kpi_value('within_limit', series, 85, '<=') == Decimal(200) / 3


class _Cursor:
    def __init__(self, present):
        self.present, self.last = present, None

    def execute(self, sql, params):
        self.last = (sql, params)

    def fetchone(self):
        sql, params = self.last
        hit = params[1] in self.present
        return (1 if hit else 0,) if 'count(*)' in sql else ((1,) if hit else None)


def test_profile_is_checked_against_the_prepared_dataset():
    profile = BEARING['profile']
    everything = {d['class_iri'] for d in profile['dimensions']} | {r['property_iri'] for r in profile['relations']} | {m['property'] for m in profile['measures']}
    verify_against_dataset(_Cursor(everything), 'd' * 64, profile)
    missing = everything - {'https://example.org/nexus/engineering-ods/vocabulary/v1/vibration'}
    with pytest.raises(ValueError, match='vibration is not used'):
        verify_against_dataset(_Cursor(missing), 'd' * 64, profile)


def test_migration_is_additive_and_records_oslc_types():
    sql = Path('deploy/infra/postgres/migrations/021_analytics_profile_dimensions.sql').read_text(encoding='utf-8').upper()
    assert 'ALTER TABLE' not in sql and 'DROP ' not in sql
    assert 'OSLC_RESOURCE_TYPE' in sql and 'EIF_ANALYTICS_PROFILE_DIM' in sql


def test_profile_tables_are_verified_and_readable():
    from backend.depo_platform.database_setup import EXPECTED_COLUMNS
    from backend.data_pipeline_service.business_mart import PROFILE_TABLES, READABLE_TABLES
    for table in ('eif_analytics_profile_dim', 'eif_analytics_profile_link', 'eif_analytics_profile_measure'):
        assert table in EXPECTED_COLUMNS and table in PROFILE_TABLES and table in READABLE_TABLES
    assert 'oslc_resource_type' in EXPECTED_COLUMNS['eif_analytics_profile_dim']


def test_profile_mart_result_has_fields_the_run_retention_needs():
    """retain_result reads source, population_entities and limited; profile marts must supply them."""
    import inspect
    from backend.data_pipeline_service import business_mart
    source = inspect.getsource(business_mart._materialize_profile)
    for key in ("'source'", "'population_entities'", "'limited'", "'dataset_id'", "'rows'", "'mart'"):
        assert key in source


def test_select_by_narrows_dimension_membership():
    value = definition()
    option = next(d for d in value['profile']['dimensions'] if d['role'] == 'option')
    assert option['select_by']['property_iri'].endswith('/verifiedBy')
    validate_definition(value)
    option['select_by'] = {'target_class_iri': 'https://x/Test'}
    with pytest.raises(ValueError, match='select_by needs property_iri'):
        validate_definition(value)
    option['select_by'] = {'property_iri': 'not an iri'}
    with pytest.raises(ValueError, match='Selection property'):
        validate_definition(value)


def test_mart_loads_members_through_the_parameterised_selection_filter():
    import inspect
    from backend.data_pipeline_service import analytics_profiles, business_mart
    assert '%s' in analytics_profiles.MEMBER_FILTER and 'sv.property_iri=%s' in analytics_profiles.MEMBER_FILTER
    assert 'MEMBER_FILTER' in inspect.getsource(business_mart._materialize_profile)
