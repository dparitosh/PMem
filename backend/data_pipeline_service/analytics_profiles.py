"""Vertical/industry analytics profiles derived from ontology, data dictionary and OSLC.

A profile replaces the fixed product/part/requirement/process mart. Every dimension maps an
ontology class to an OSLC resource type (the common information model), every relationship
is an ontology object property, every measure is an ontology datatype property with a unit
from the data dictionary, and KPIs are structured formulas over those measures. Nothing here
accepts SQL; identifiers are bound as parameters and validated against the prepared dataset.
"""
import re

OSLC = 'http://open-services.net/ns/'
# Common information model: OSLC core domain resource types a dimension may map to.
OSLC_RESOURCE_TYPES = {
    OSLC + 'rm#Requirement', OSLC + 'rm#RequirementCollection',
    OSLC + 'qm#TestCase', OSLC + 'qm#TestResult', OSLC + 'qm#TestPlan', OSLC + 'qm#TestExecutionRecord', OSLC + 'qm#TestScript',
    OSLC + 'cm#ChangeRequest', OSLC + 'cm#ChangeNotice',
    OSLC + 'am#Resource', OSLC + 'am#LinkType',
    OSLC + 'config#Configuration', OSLC + 'config#Component', OSLC + 'config#Baseline',
    OSLC + 'auto#AutomationPlan', OSLC + 'auto#AutomationRequest', OSLC + 'auto#AutomationResult',
}
AGGREGATIONS = {'sum', 'average', 'minimum', 'maximum'}
KPI_OPS = {'count', 'within_limit'} | AGGREGATIONS
_ROLE = re.compile(r'^[a-z][a-z0-9_]{0,62}$')
PROFILE_KEYS = {'vertical', 'industry', 'ontology_id', 'dimensions', 'relations', 'measures', 'kpis', 'history'}

# Membership predicate shared by validation and mart loading (parameters only, never SQL text).
# A member has the dimension class AND an IRI-valued select_by property, optionally to a target class.
MEMBER_FILTER = """EXISTS (SELECT 1 FROM eif_semantic_values sv WHERE sv.dataset_id=t.dataset_id AND sv.subject_iri=t.iri
    AND sv.property_iri=%s AND sv.value_kind='iri' AND (%s::text IS NULL OR EXISTS (SELECT 1 FROM eif_semantic_terms tt
    WHERE tt.dataset_id=sv.dataset_id AND tt.iri=sv.lexical_value AND tt.types @> ARRAY[%s::text])))"""
SELECT_MEMBERS_COUNT = ("SELECT count(*) FROM eif_semantic_terms t WHERE t.dataset_id=%s AND t.term_kind='individual' "
                        "AND t.types @> ARRAY[%s]::text[] AND " + MEMBER_FILTER)


def _text(value, field, low=1, high=200):
    if not isinstance(value, str) or not low <= len(value.strip()) <= high:
        raise ValueError(f'{field} must be {low}-{high} characters')
    return value.strip()


def _iri(value, field):
    if not isinstance(value, str) or not value or len(value.encode()) > 800 or any(c.isspace() for c in value):
        raise ValueError(f'{field} must be a vocabulary IRI')
    return value


def validate_profile(profile):
    """Structural validation; ontology membership is checked separately against the dataset."""
    if not isinstance(profile, dict) or set(profile) - PROFILE_KEYS:
        raise ValueError('An analytics profile needs vertical, industry, dimensions, relations, measures and KPIs')
    _text(profile.get('vertical'), 'Vertical', 2, 80)
    _text(profile.get('industry'), 'Industry', 2, 80)
    if 'ontology_id' in profile:
        _text(profile['ontology_id'], 'Ontology ID', 1, 200)
    dimensions = profile.get('dimensions')
    if not isinstance(dimensions, list) or not 1 <= len(dimensions) <= 12:
        raise ValueError('Define 1-12 dimensions, each an ontology class mapped to an OSLC resource type')
    roles = set()
    for item in dimensions:
        if not isinstance(item, dict) or set(item) - {'role', 'class_iri', 'oslc_resource_type', 'label', 'select_by'}:
            raise ValueError('Each dimension needs role, class_iri, oslc_resource_type and optional label and select_by')
        if 'select_by' in item:
            # Narrow membership by an ontology relationship when the class alone is too broad,
            # e.g. "Documents that are verified by a Test" for decision alternatives.
            rule = item['select_by']
            if not isinstance(rule, dict) or set(rule) - {'property_iri', 'target_class_iri'} or 'property_iri' not in rule:
                raise ValueError('select_by needs property_iri and an optional target_class_iri')
            _iri(rule['property_iri'], 'Selection property')
            if 'target_class_iri' in rule:
                _iri(rule['target_class_iri'], 'Selection target class')
        role = item.get('role')
        if not isinstance(role, str) or not _ROLE.fullmatch(role) or role in roles:
            raise ValueError('Dimension roles must be unique lowercase identifiers')
        roles.add(role)
        _iri(item.get('class_iri'), 'Dimension class')
        if item.get('oslc_resource_type') not in OSLC_RESOURCE_TYPES:
            raise ValueError(f'Dimension {role} must map to a supported OSLC resource type')
        if 'label' in item:
            _text(item['label'], 'Dimension label', 1, 120)
    relations = profile.get('relations', [])
    if not isinstance(relations, list) or len(relations) > 24:
        raise ValueError('Define at most 24 relationships')
    names = set()
    for item in relations:
        if not isinstance(item, dict) or set(item) != {'name', 'property_iri', 'from_role', 'to_role'}:
            raise ValueError('Each relationship needs name, property_iri, from_role and to_role')
        name = _text(item['name'], 'Relationship name', 1, 100)
        if name in names or item['from_role'] not in roles or item['to_role'] not in roles:
            raise ValueError('Relationships need distinct names and declared dimension roles')
        names.add(name)
        _iri(item['property_iri'], 'Relationship property')
    measures = profile.get('measures', [])
    if not isinstance(measures, list) or len(measures) > 24:
        raise ValueError('Define at most 24 measures')
    measure_names = set()
    for item in measures:
        if not isinstance(item, dict) or set(item) - {'name', 'role', 'property', 'unit', 'dictionary_term'} or {'name', 'role', 'property', 'unit'} - set(item):
            raise ValueError('Each measure needs name, role, property and unit (from the data dictionary)')
        name = _text(item['name'], 'Measure name', 1, 100)
        if name in measure_names or item['role'] not in roles:
            raise ValueError('Measures need distinct names on declared dimension roles')
        measure_names.add(name)
        _iri(item['property'], 'Measure property')
        _text(item['unit'], 'Measure unit', 1, 40)
        if 'dictionary_term' in item:
            _text(item['dictionary_term'], 'Data dictionary term', 1, 200)
    kpis = profile.get('kpis', [])
    if not isinstance(kpis, list) or len(kpis) > 24:
        raise ValueError('Define at most 24 KPIs')
    kpi_names = set()
    for item in kpis:
        if not isinstance(item, dict) or item.get('op') not in KPI_OPS:
            raise ValueError('KPI formula must be one of: ' + ', '.join(sorted(KPI_OPS)))
        name = _text(item.get('name'), 'KPI name', 1, 100)
        if name in kpi_names or name in measure_names:
            raise ValueError('KPI names must be distinct from each other and from measures')
        kpi_names.add(name)
        if item['op'] == 'count':
            if set(item) - {'where'} != {'name', 'op', 'role'} or item['role'] not in roles:
                raise ValueError('A count KPI needs name, op and a declared role')
            if 'where' in item:
                where = item['where']
                if not isinstance(where, dict) or set(where) != {'property_iri', 'equals'}:
                    raise ValueError('A filtered count KPI needs where.property_iri and where.equals')
                _iri(where['property_iri'], 'KPI filter property')
                _text(where['equals'], 'KPI filter value', 1, 200)
        elif item['op'] in AGGREGATIONS:
            if set(item) != {'name', 'op', 'measure'} or item['measure'] not in measure_names:
                raise ValueError('An aggregate KPI needs name, op and a declared measure')
        else:
            if set(item) != {'name', 'op', 'measure', 'comparator', 'limit'} or item['measure'] not in measure_names \
                    or item['comparator'] not in {'<=', '>='} or isinstance(item['limit'], bool) or not isinstance(item['limit'], (int, float)):
                raise ValueError('A within_limit KPI needs a declared measure, comparator <= or >=, and a numeric limit')
    if 'history' in profile:
        validate_history(profile['history'], roles)
    return profile


HISTORY_SOURCE = re.compile(r'[a-z][a-z0-9_-]{0,40}')


def validate_history(history, roles):
    """Which dimension properties keep their history (versions and value changes), and which source feeds them."""
    if not isinstance(history, dict) or set(history) - {'source', 'track'} or not isinstance(history.get('source'), str) \
            or not HISTORY_SOURCE.fullmatch(history['source']):
        raise ValueError('history needs a source name and a track list')
    track = history.get('track')
    if not isinstance(track, list) or not 1 <= len(track) <= 24:
        raise ValueError('history.track lists 1-24 properties to keep history for')
    seen = set()
    for item in track:
        if not isinstance(item, dict) or set(item) - {'role', 'property_iri', 'label'} or item.get('role') not in roles:
            raise ValueError('Each tracked property needs a declared dimension role, property_iri and an optional label')
        _iri(item.get('property_iri'), 'Tracked property')
        if (item['role'], item['property_iri']) in seen:
            raise ValueError('A tracked property is listed twice')
        seen.add((item['role'], item['property_iri']))
        if 'label' in item:
            _text(item['label'], 'Tracked property label', 1, 120)
    return history


def verify_against_dataset(cursor, dataset_id, profile):
    """Every class and property must exist in the prepared (ontology-derived) dataset."""
    problems = []
    for item in profile['dimensions']:
        cursor.execute("SELECT count(*) FROM eif_semantic_terms WHERE dataset_id=%s AND term_kind='individual' AND types @> ARRAY[%s]::text[]",
                       (dataset_id, item['class_iri']))
        if not cursor.fetchone()[0]:
            problems.append(f"dimension {item['role']}: no records of class {item['class_iri']}")
    properties = {r['property_iri'] for r in profile.get('relations', [])} | {m['property'] for m in profile.get('measures', [])} \
        | {d['select_by']['property_iri'] for d in profile['dimensions'] if 'select_by' in d} \
        | {k['where']['property_iri'] for k in profile.get('kpis', []) if 'where' in k}
    for item in profile['dimensions']:
        rule = item.get('select_by')
        if rule:
            cursor.execute(SELECT_MEMBERS_COUNT, (dataset_id, item['class_iri'], rule['property_iri'],
                                                  rule.get('target_class_iri'), rule.get('target_class_iri')))
            if not cursor.fetchone()[0]:
                problems.append(f"dimension {item['role']}: no {item['class_iri']} records have {rule['property_iri']}")
    for prop in sorted(properties):
        cursor.execute('SELECT 1 FROM eif_semantic_values WHERE dataset_id=%s AND property_iri=%s LIMIT 1', (dataset_id, prop))
        if not cursor.fetchone():
            problems.append(f'property {prop} is not used in this dataset')
    if problems:
        raise ValueError('Profile does not match the prepared dataset: ' + '; '.join(problems[:8]))
