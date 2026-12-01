from copy import deepcopy

import pytest
from fastapi import HTTPException
from rdflib import Graph, Namespace, OWL, RDF

from backend.depo_platform import approval_matrix
from backend.depo_platform.bridge_contract import digest
from backend.mesh_store import InMemoryRegistry
from backend.oslc_service import correction_closure as closure
from backend.oslc_service import corrective_orders as orders


RUN = 'goal-a'
PLAN = 'urn:prevention:plan'
CONTROL = 'urn:control:revised'
RECORD = 'urn:prevention:record'
LESSON = 'urn:lessons:verified'
ORDER = 'urn:eif:change-order:prevention-uuid'


@pytest.fixture
def scenario(monkeypatch):
    monkeypatch.setattr(orders, 'store', InMemoryRegistry())
    monkeypatch.setattr(orders, 'identify',
                        lambda *args, **kwargs: {'number': 'CO-CORRECTION', 'object_id': 'correction-uuid'})
    monkeypatch.setattr(closure, 'identify',
                        lambda *args, **kwargs: {'number': 'CO-PREVENTION', 'object_id': 'prevention-uuid'})
    monkeypatch.setattr(closure, 'review_actor', lambda request, token, role: actor_by_role[role])
    actor_by_role = {'decision_reviewer': 'requester', 'evidence_reviewer': 'reviewer', 'release_authorizer': 'authorizer'}
    handoff = {'decision_run_id': RUN, 'governed_request_id': 'parent-cr', 'change_request_number': 'CR-001',
               'selected_option_iri': 'urn:option:a', 'event_processing_order_number': 'CO-EVENT',
               'source_change_id': 'urn:change:cr', 'affected_revision_iri': 'urn:part:rev-b',
               'configuration_iri': 'urn:config:baseline'}
    for action, revision in [('prepare', 0), ('accept', 1), ('authorize', 2)]:
        orders.apply_command(RUN, orders.CorrectionOrderCommand(action=action, expected_revision=revision),
                             actor_by_role['release_authorizer'], handoff)
    change = orders.store.get('decision:' + RUN)
    implementation = {
        'status': 'effective', 'evidence_mode': 'source', 'actual_work_iri': 'urn:work:actual',
        'effectiveness_result_iri': 'urn:qm:effectiveness', 'work_publication_revision': 'work-version',
        'result_publication_revision': 'qm-version', 'completed_at': '2025-01-02T00:00:00Z',
        'observed_at': '2025-01-03T00:00:00Z', 'order_iri': 'urn:eif:change-order:correction-uuid',
        'plan_digest': change['plan_digest'],
    }
    change['implementation'] = {**implementation, 'evidence_digest': digest(implementation)}
    pinned = dict(implementation)
    monkeypatch.setattr(closure, 'verify_implementation', lambda *args: dict(pinned))
    links = {
        'changeRequest': handoff['source_change_id'], 'option': handoff['selected_option_iri'],
        'applicableRevision': handoff['affected_revision_iri'], 'configuration': handoff['configuration_iri'],
        'correctiveOrder': implementation['order_iri'], 'effectivenessResult': implementation['effectiveness_result_iri'],
    }
    published = {
        PLAN: {'kind': 'PreventionPlan', 'links': {**links, 'updatedControl': CONTROL}, 'revision': 'plan-version',
               'values': {'preventionScope': 'same_change_request'}},
        RECORD: {'kind': 'PreventionControlUpdate', 'revision': 'control-version',
                 'links': {**links, 'preventionOrder': ORDER, 'preventionPlan': PLAN, 'updatedControl': CONTROL},
                 'values': {'implementedAt': '2025-01-04T00:00:00Z'}},
        LESSON: {'kind': 'ClosureLesson', 'revision': 'lesson-version',
                 'links': {**links, 'preventionOrder': ORDER, 'preventionRecord': RECORD},
                 'values': {'lessonSummary': 'Review this control on similar applications.'}},
    }

    def resolve(iri, kinds, expected_links):
        record = published[iri]
        if kinds != {closure.DEC + record['kind']} or expected_links != record['links']:
            raise HTTPException(409, 'Wrong evidence scope')
        return record['revision'], {
            closure.DEC + name: [{'value': value}] for name, value in record['values'].items()
        }

    monkeypatch.setattr(closure, '_resource', resolve)
    return actor_by_role, pinned, published


def command(action, revision):
    scope = {'prevention_plan_iri': PLAN, 'control_iri': CONTROL} if action == 'prepare' else {}
    payload = closure.PreventionCommand(action=action, expected_revision=revision, **scope)
    return closure.prevention_command(RUN, payload, None)['order']


def order_state():
    return orders.correction_order_status(RUN)['order']


def authorize_prevention():
    prepared = command('prepare', order_state()['revision'])
    reviewed = command('accept', prepared['revision'])
    authorized = command('authorize', reviewed['revision'])
    retained = orders.store.get('decision:' + RUN)['prevention']
    retained['history'][-1]['at'] = '2025-01-03T00:00:00Z'
    return authorized


def attest_prevention(revision, iri=RECORD):
    payload = closure.PreventionEvidenceCommand(expected_revision=revision, prevention_record_iri=iri)
    return closure.record_prevention(RUN, payload, None)['order']


def close(revision):
    payload = closure.ClosureCommand(expected_revision=revision, lesson_iri=LESSON)
    return closure.close_case(RUN, payload, None)['order']


def test_app_led_d7_uses_distinct_order_and_d8_retains_immutable_lesson(scenario):
    authorized = authorize_prevention()
    assert authorized['issued_order_number'] == 'CO-CORRECTION'
    assert authorized['prevention']['issued_order_number'] == 'CO-PREVENTION'
    assert 'closure' not in authorized
    with pytest.raises(HTTPException, match='Verify prevention evidence'):
        close(authorized['revision'])
    verified = attest_prevention(authorized['revision'])
    assert verified['prevention']['record_iri'] == RECORD
    assert attest_prevention(authorized['revision']) == verified
    closed = close(verified['revision'])
    assert closed['closure']['status'] == 'closed'
    assert closed['closure']['closed_by'] == 'authorizer'
    assert closed['closure']['lesson_iri'] == LESSON
    assert closed['closure']['lesson_summary'] == scenario[2][LESSON]['values']['lessonSummary']
    assert close(verified['revision']) == order_state() == closed


def test_d7_requires_effective_d6_evidence(scenario):
    change = orders.store.get('decision:' + RUN)
    evidence = change['implementation']
    evidence.pop('evidence_digest')
    evidence['status'] = 'ineffective'
    evidence['evidence_digest'] = digest(evidence)
    with pytest.raises(HTTPException, match='Verify effectiveness at D6'):
        command('prepare', order_state()['revision'])


def test_d7_rejects_scope_expansion(scenario):
    scenario[2][PLAN]['values']['preventionScope'] = 'expanded_scope'
    with pytest.raises(HTTPException, match='linked Change Request'):
        command('prepare', order_state()['revision'])
    assert 'prevention' not in order_state()


def test_d7_rechecks_pinned_plan_before_authorization(scenario):
    submitted = command('prepare', order_state()['revision'])
    reviewed = command('accept', submitted['revision'])
    scenario[2][PLAN]['revision'] = 'unreviewed-version'
    with pytest.raises(HTTPException, match='plan changed'):
        command('authorize', reviewed['revision'])
    assert order_state() == reviewed


def test_d7_uses_existing_separation_policy(scenario, monkeypatch):
    actors = scenario[0]
    actors['release_authorizer'] = actors['evidence_reviewer']
    matrix = deepcopy(approval_matrix.DEFAULT)
    matrix['distinct_stage_actors'] = True
    monkeypatch.setattr(approval_matrix, 'current', lambda: matrix)
    prepared = command('prepare', order_state()['revision'])
    reviewed = command('accept', prepared['revision'])
    with pytest.raises(HTTPException) as blocked:
        command('authorize', reviewed['revision'])
    assert blocked.value.status_code == 403
    assert order_state()['prevention']['state'] == 'accepted'


@pytest.mark.parametrize('defect', ['wrong_order', 'before_authorization', 'mixed_provenance'])
def test_d7_rejects_wrong_order_stale_or_mixed_evidence(scenario, defect):
    authorized = authorize_prevention()
    record = scenario[2][RECORD]
    if defect == 'wrong_order':
        record['links']['preventionOrder'] = 'urn:eif:change-order:correction-uuid'
    elif defect == 'before_authorization':
        record['values']['implementedAt'] = '2024-01-01T00:00:00Z'
    else:
        record['values']['evidenceMode'] = 'demonstration'
    with pytest.raises(HTTPException) as blocked:
        attest_prevention(authorized['revision'])
    assert blocked.value.status_code == 409
    assert 'record_iri' not in order_state()['prevention']


@pytest.mark.parametrize('defect', ['changed_d6', 'changed_d7', 'wrong_lesson'])
def test_d8_rejects_evidence_changed_after_verification(scenario, defect):
    authorized = authorize_prevention()
    verified = attest_prevention(authorized['revision'])
    if defect == 'changed_d6':
        scenario[1]['result_publication_revision'] = 'updated-qm'
    elif defect == 'changed_d7':
        scenario[2][RECORD]['revision'] = 'updated-control'
    else:
        scenario[2][LESSON]['links']['preventionRecord'] = 'urn:prevention:other'
    with pytest.raises(HTTPException) as blocked:
        close(verified['revision'])
    assert blocked.value.status_code == 409
    assert 'closure' not in order_state()


def test_d7_d8_terms_are_declared_in_ceim():
    model = Graph().parse('data/ceim/ceim-decision-v1.ttl', format='turtle')
    dec = Namespace(closure.DEC)
    for term in ('PreventionPlan', 'PreventionControlUpdate', 'ClosureLesson'):
        assert (dec[term], RDF.type, OWL.Class) in model
    for term in ('updatedControl', 'preventionOrder', 'preventionPlan', 'preventionRecord'):
        assert (dec[term], RDF.type, OWL.ObjectProperty) in model
    for term in ('preventionScope', 'implementedAt', 'lessonSummary'):
        assert (dec[term], RDF.type, OWL.DatatypeProperty) in model
