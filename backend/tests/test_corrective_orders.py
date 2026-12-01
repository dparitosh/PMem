from copy import deepcopy

import pytest
from fastapi import HTTPException

from backend.depo_platform import approval_matrix
from backend.mesh_store import InMemoryRegistry
from backend.oslc_service import corrective_orders as orders


@pytest.fixture
def handoff(monkeypatch):
    monkeypatch.setattr(orders, 'store', InMemoryRegistry())
    monkeypatch.setattr(orders, 'identify',
                        lambda *args, **kwargs: {'number': 'CO-CORRECTION', 'object_id': 'order-uuid'})
    return {'decision_run_id': 'goal-a', 'governed_request_id': 'parent-cr', 'change_request_number': 'CR-001',
            'selected_option_iri': 'urn:option:a', 'event_processing_order_number': 'CO-EVENT'}


def apply(scope, action, revision=0, actor='Named reviewer'):
    return orders.apply_command(scope['decision_run_id'], orders.CorrectionOrderCommand(
        action=action, expected_revision=revision), actor, scope)['order']


def test_corrective_order_is_distinct_and_requires_fresh_scope_and_revision(handoff):
    created = apply(handoff, 'prepare')
    assert created['state'] == 'submitted' and created['issued_order_number'] is None
    assert apply(handoff, 'prepare') == created
    with pytest.raises(HTTPException) as wrong_stage:
        apply(handoff, 'authorize', created['revision'])
    assert wrong_stage.value.status_code == 409
    with pytest.raises(HTTPException) as changed_scope:
        apply({**handoff, 'selected_option_iri': 'urn:option:b'}, 'accept', created['revision'])
    assert changed_scope.value.status_code == 409
    with pytest.raises(HTTPException) as duplicate:
        apply({**handoff, 'decision_run_id': 'goal-b'}, 'prepare')
    assert duplicate.value.status_code == 409
    accepted = apply(handoff, 'accept', created['revision'])
    authorized = apply(handoff, 'authorize', accepted['revision'])
    assert authorized['state'] == 'authorized'
    assert authorized['issued_order_number'] == 'CO-CORRECTION'
    assert authorized['parent_change_request_number'] == 'CR-001'
    assert authorized['authorized_by'] == 'Named reviewer'


def test_corrective_order_preserves_distinct_stage_actor_policy(handoff, monkeypatch):
    matrix = deepcopy(approval_matrix.DEFAULT)
    matrix['distinct_stage_actors'] = True
    monkeypatch.setattr(approval_matrix, 'current', lambda: matrix)
    submitted = apply(handoff, 'prepare')
    accepted = apply(handoff, 'accept', submitted['revision'])
    with pytest.raises(HTTPException) as blocked:
        apply(handoff, 'authorize', accepted['revision'])
    assert blocked.value.status_code == 403
    assert apply(handoff, 'authorize', accepted['revision'], actor='Named authorizer')['state'] == 'authorized'


@pytest.mark.parametrize('outcome, defect, modes', [
    ('effective', None, (None, None)),
    ('ineffective', None, (None, None)),
    ('effective', None, ('demonstration', 'demonstration')),
    ('effective', 'mixed_modes', ('demonstration', None)),
    ('effective', 'unknown_mode', ('other', 'other')),
    ('effective', 'wrong_order', (None, None)),
    ('effective', 'work_before_order', (None, None)),
    ('effective', 'test_before_work', (None, None)),
    ('effective', 'no_publication', (None, None)),
    ('effective', 'wrong_work', (None, None)),
])
def test_d6_requires_scoped_post_implementation_evidence(handoff, monkeypatch, outcome, defect, modes):
    import json
    from backend.Services.oslc_service import OSLCService
    from backend.oslc_service.correction_evidence import DEC, QM_TEST_RESULT

    handoff.update(source_change_id='urn:change:cr', affected_revision_iri='urn:part:rev-b',
                   configuration_iri='urn:config:baseline')
    proposal = apply(handoff, 'prepare')
    accepted = apply(handoff, 'accept', proposal['revision'])
    authorized = apply(handoff, 'authorize', accepted['revision'])
    change = orders.store.get('decision:goal-a')
    change['history'][-1]['at'] = '2025-01-01T00:00:00Z'
    monkeypatch.setattr(orders, 'review_actor', lambda *args: 'Named evidence reviewer')

    common = {
        'correctiveOrder': authorized['order_iri'], 'changeRequest': handoff['source_change_id'],
        'option': handoff['selected_option_iri'], 'applicableRevision': handoff['affected_revision_iri'],
        'configuration': handoff['configuration_iri'],
    }
    work_iri, result_iri = 'urn:work:actual', 'urn:qm:effectiveness'
    values = {
        work_iri: ('ActualWorkRecord', {'completedAt': '2025-01-02T00:00:00Z'}, common),
        result_iri: ('EffectivenessResult',
                     {'observedAt': '2025-01-03T00:00:00Z', 'effectivenessVerdict': outcome},
                     {**common, 'implementationRecord': work_iri}),
    }

    def read(qualified_id, *, required_rdf_types):
        iri = qualified_id.removeprefix('uri:')
        kind, source_fields, source_links = values[iri]
        fields, links = dict(source_fields), dict(source_links)
        mode = modes[0 if iri == work_iri else 1]
        if mode is not None:
            fields['evidenceMode'] = mode
        if iri == work_iri and defect == 'work_before_order':
            fields['completedAt'] = '2024-12-31T00:00:00Z'
        if iri == result_iri and defect == 'test_before_work':
            fields['observedAt'] = '2025-01-01T10:00:00Z'
        if iri == result_iri and defect == 'wrong_order':
            links['correctiveOrder'] = 'urn:eif:change-order:event'
        if iri == result_iri and defect == 'wrong_work':
            links['implementationRecord'] = 'urn:work:unrelated'
        return {
            'rdf:type': [QM_TEST_RESULT] if iri == result_iri else ['OntologyResource'],
            'properties': {'iri': iri, 'rdf_types': [DEC + kind, *([QM_TEST_RESULT] if iri == result_iri else [])],
                           'publication_revision': None if defect == 'no_publication' else 'published',
                           'rdf_properties': json.dumps({DEC + key: [{'value': value}] for key, value in fields.items()})},
            'outgoingLinks': [{'predicate': DEC + key, 'targetUriIdentity': value} for key, value in links.items()],
        }

    monkeypatch.setattr(OSLCService, 'get_resource', read)
    body = orders.ImplementationEvidenceCommand(expected_revision=authorized['revision'],
                                                actual_work_iri=work_iri, effectiveness_result_iri=result_iri)
    if defect:
        with pytest.raises(HTTPException) as error:
            orders.record_implementation('goal-a', body, None)
        assert error.value.status_code == 409
        assert 'implementation' not in orders.correction_order_status('goal-a')['order']
    else:
        result = orders.record_implementation('goal-a', body, None)['order']
        assert result['state'] == 'authorized' and result['implementation']['status'] == outcome
        assert result['implementation']['evidence_mode'] == (modes[0] or 'source')
        assert result['implementation']['verified_by'] == 'Named evidence reviewer'
        assert result['implementation']['actual_work_iri'] == work_iri
        assert result['revision'] == authorized['revision'] + 1
        assert orders.record_implementation('goal-a', body, None)['order'] == result


def test_provider_approval_replay_and_outcome_preserve_order_scope(handoff, monkeypatch):
    from backend.depo_platform.bridge_contract import digest
    from backend.oslc_service import corrective_orders as orders

    handoff.update(source_provider_id='plm-sandbox', source_change_id='urn:plm:cr',
                   affected_revision_iri='urn:plm:rev', configuration_iri='urn:plm:config',
                   handoff_digest='b' * 64)
    scope = orders._approval_scope(handoff, 'PLM-CO-10')
    proof = {'scope': scope.model_dump(), 'approval_id': 'approval-10',
             'provider_revision': 'rev-2', 'approved_by': 'PLM reviewer',
             'approved_at': '2025-01-01T00:00:00Z', 'stage': 'D6',
             'action': 'authorize_correction', 'decision': 'approved'}
    approval = {**proof, 'evidence_digest': digest(proof)}
    monkeypatch.setattr(orders, 'service_write_identity', lambda *args, **kwargs: 'named-plm-connector')
    monkeypatch.setattr(orders, 'read_handoff', lambda _: handoff)
    monkeypatch.setattr(orders, 'verify_provider_approval',
                        lambda reference, actual_scope: approval if (reference, actual_scope) == ('approval-10', scope) else {})
    body = orders.ProviderOrderCommand(approval_id='approval-10', external_order_id='PLM-CO-10')
    issued = orders.record_provider_authorization('goal-a', body, None)
    assert orders.record_provider_authorization('goal-a', body, None) == issued
    order = issued['order']
    assert order['state'] == 'authorized' and order['authorized_by'] == 'PLM reviewer'
    assert order['provider_approval']['scope']['external_order_id'] == 'PLM-CO-10'
    outcome = orders.correction_outcome('goal-a')
    assert outcome['source_change_id'] == 'urn:plm:cr'
    assert outcome['delivery']['provider_acknowledgment'] == 'unverified'
    assert outcome['outcome_digest'] == digest({key: value for key, value in outcome.items()
                                               if key not in {'delivery', 'outcome_digest'}})
    retained = orders.store.get('decision:goal-a')
    retained['provider_approval'] = {**approval, 'approved_by': 'replacement actor'}
    with pytest.raises(HTTPException) as invalid:
        orders.correction_outcome('goal-a')
    assert invalid.value.status_code == 409


def test_outcome_acknowledgment_is_provider_scoped_and_version_bound(handoff, monkeypatch):
    from backend.depo_platform.bridge_contract import digest

    handoff.update(source_provider_id='plm-sandbox', source_change_id='urn:plm:cr', source_issue_id='urn:qm:issue')
    submitted = apply(handoff, 'prepare')
    accepted = apply(handoff, 'accept', submitted['revision'])
    apply(handoff, 'authorize', accepted['revision'])
    for name, value in {
        'AUTH_MODE': 'token', 'OSLC_REMOTE_ENABLED': 'true', 'OSLC_OUTCOME_RECEIPT_ACTOR': 'plm-service',
        'OSLC_OUTCOME_RECEIPT_PROVIDER_ID': 'plm-sandbox', 'OSLC_OUTCOME_RECEIPT_COLLECTION_PATH': 'receipts',
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(orders, 'service_write_identity', lambda actor, **kw: actor)
    with pytest.raises(HTTPException) as unrelated:
        orders.provider_correction_outcome('goal-a', 'other-plm-service')
    assert unrelated.value.status_code == 404
    monkeypatch.setenv('OSLC_OUTCOME_RECEIPT_PROVIDER_ID', 'other-plm')
    with pytest.raises(HTTPException) as other_provider:
        orders.provider_correction_outcome('goal-a', 'plm-service')
    assert other_provider.value.status_code == 404
    monkeypatch.setenv('OSLC_OUTCOME_RECEIPT_PROVIDER_ID', 'plm-sandbox')

    outcome = orders.provider_correction_outcome('goal-a', 'plm-service')
    assert outcome['delivery']['provider_acknowledgment'] == 'unverified'

    def verify(receipt_id, scope):
        assert scope.source_change_id == 'urn:plm:cr' and scope.source_issue_id == 'urn:qm:issue'
        assert scope.corrective_order_id == 'urn:eif:change-order:order-uuid'
        assert scope.outcome_digest == outcome['outcome_digest']
        receipt = {'receipt_id': receipt_id, 'status': 'recorded', 'scope': scope.model_dump(),
                   'provider_revision': 'plm-rev-5', 'received_at': '2025-01-01T00:00:00Z'}
        return {**receipt, 'evidence_digest': digest(receipt)}

    monkeypatch.setattr(orders, 'verify_outcome_receipt', verify)
    body = orders.OutcomeAcknowledgment(receipt_id='delivery-10', outcome_digest=outcome['outcome_digest'])
    acknowledged = orders.record_outcome_acknowledgment('goal-a', body, 'plm-service')
    assert acknowledged['outcome_digest'] == outcome['outcome_digest']
    assert acknowledged['delivery']['provider_acknowledgment'] == 'verified'
    assert acknowledged['delivery']['receipt']['receipt_id'] == 'delivery-10'
    assert orders.record_outcome_acknowledgment('goal-a', body, 'plm-service') == acknowledged
    with pytest.raises(HTTPException) as conflict:
        orders.record_outcome_acknowledgment('goal-a', body.model_copy(update={'receipt_id': 'delivery-11'}),
                                             'plm-service')
    assert conflict.value.status_code == 409

    change = orders.store.get('decision:goal-a')
    orders.store.put('decision:goal-a', {**change, 'revision': change['revision'] + 1})
    updated = orders.correction_outcome('goal-a')
    assert updated['outcome_digest'] != acknowledged['outcome_digest']
    assert updated['delivery']['provider_acknowledgment'] == 'unverified'
    with pytest.raises(HTTPException) as stale:
        orders.record_outcome_acknowledgment('goal-a', body, 'plm-service')
    assert stale.value.status_code == 409


def test_ontology_named_approval_requires_service_credential(monkeypatch):
    from types import SimpleNamespace
    from backend.depo_platform import authorization, project_approval

    checks = []
    def service(request, payload, *, token_env):
        checks.append(token_env)
        if request.headers.get('authorization') != 'Bearer service':
            raise HTTPException(403, 'Service credential required')
        return 'service-actor'

    def reviewer(token, role):
        checks.append(role)
        return 'named-reviewer'

    monkeypatch.setattr(authorization, 'approval_identity', service)
    monkeypatch.setattr(project_approval, '_personal_actor', reviewer)
    with pytest.raises(HTTPException):
        project_approval.ontology_publication_actor(
            SimpleNamespace(headers={'x-api-key': 'eif_approval_example'}), 'authorize')
    assert checks == ['ONTOLOGY_APPROVAL_TOKEN']
    both = SimpleNamespace(headers={'authorization':'Bearer service','x-api-key':'eif_approval_example'})
    assert project_approval.ontology_publication_actor(both, 'authorize') == 'named-reviewer'
    assert project_approval.ontology_publication_actor(both, 'execute') == 'service-actor'
    assert checks == ['ONTOLOGY_APPROVAL_TOKEN', 'ONTOLOGY_APPROVAL_TOKEN', 'release_authorizer',
                      'ONTOLOGY_APPROVAL_TOKEN']
