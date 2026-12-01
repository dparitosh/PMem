from copy import deepcopy

import httpx
import pytest

from backend.depo_platform import peer_http
from backend.depo_platform.bridge_contract import digest
from backend.oslc_service.provider_approvals import (
    CorrectionApprovalScope,
    OutcomeDeliveryScope,
    ProviderApprovalRejected,
    ProviderApprovalUnavailable,
    verify_outcome_receipt,
    verify_provider_approval,
)


@pytest.fixture
def authoritative_approval(monkeypatch):
    for key, value in {
        'OSLC_PROVIDER_APPROVALS_ENABLED': 'true',
        'OSLC_REMOTE_ENABLED': 'true',
        'OSLC_REMOTE_BASE_URL': 'https://plm.example.test/sandbox',
        'OSLC_REMOTE_TOKEN': 'fixture-service-credential',
        'OSLC_APPROVAL_PROVIDER_ID': 'sandbox-plm',
        'OSLC_APPROVAL_COLLECTION_PATH': 'api/v1/approvals',
    }.items():
        monkeypatch.setenv(key, value)

    scope = CorrectionApprovalScope(
        source_provider_id='sandbox-plm', source_change_id='CR-100', external_order_id='CO-200',
        governed_request_id='EIF-300', selected_option_iri='urn:eif:option:one',
        affected_revision_iri='urn:eif:revision:one', configuration_iri='urn:eif:config:one',
        handoff_digest='a' * 64,
    )
    payload = {
        'approval_id': 'approval-100', 'provider_revision': 'version-7',
        'approved_by': 'provider:user:300', 'approved_at': '2020-10-04T10:00:00Z',
        'stage': 'D6', 'action': 'authorize_correction', 'decision': 'approved',
        'scope': scope.model_dump(),
    }
    requests = []

    def read(method, endpoint, *, headers, **kwargs):
        requests.append((method, endpoint, headers, kwargs['budget']))
        return httpx.Response(200, json=payload, request=httpx.Request(method, endpoint))

    monkeypatch.setattr(peer_http, 'peer_response', read)
    return scope, payload, requests


def test_provider_approval_uses_authenticated_configured_get_and_retains_exact_receipt(authoritative_approval):
    scope, payload, requests = authoritative_approval
    receipt = verify_provider_approval('approval-100', scope)
    assert receipt == {**payload, 'evidence_digest': digest(payload)}
    method, url, headers, budget = requests.pop()
    assert method == 'GET' and url == 'https://plm.example.test/sandbox/api/v1/approvals/approval-100'
    assert headers['Authorization'] == 'Bearer fixture-service-credential'
    assert 0 < budget <= 15


@pytest.mark.parametrize('approval_id', [
    'https://other.example.test/approval', '../approval', 'approval%2Fother',
    'approval?x=y', '//other.example.test', 'approval#fragment',
])
def test_provider_approval_identifier_cannot_redirect_lookup(authoritative_approval, approval_id):
    scope, _, requests = authoritative_approval
    with pytest.raises(ProviderApprovalRejected):
        verify_provider_approval(approval_id, scope)
    assert not requests


@pytest.mark.parametrize('config_setting,value', [
    ('OSLC_PROVIDER_APPROVALS_ENABLED', 'false'),
    ('OSLC_REMOTE_ENABLED', 'false'),
    ('OSLC_REMOTE_BASE_URL', 'http://plm.example.test'),
    ('OSLC_REMOTE_BASE_URL', ''),
    ('OSLC_REMOTE_TOKEN', ''),
    ('OSLC_APPROVAL_COLLECTION_PATH', '../other'),
    ('OSLC_APPROVAL_COLLECTION_PATH', 'other?path=one'),
])
def test_provider_approval_requires_explicit_https_binding(authoritative_approval, monkeypatch, config_setting, value):
    scope, _, requests = authoritative_approval
    monkeypatch.setenv(config_setting, value)
    with pytest.raises(ProviderApprovalUnavailable):
        verify_provider_approval('approval-100', scope)
    assert not requests


def test_provider_id_must_match_case_before_lookup(authoritative_approval):
    scope, _, requests = authoritative_approval
    with pytest.raises(ProviderApprovalRejected):
        verify_provider_approval('approval-100', scope.model_copy(update={'source_provider_id': 'other-plm'}))
    assert not requests


@pytest.mark.parametrize('field,value', [
    ('source_provider_id', 'other-plm'),
    ('source_change_id', 'CR-101'),
    ('external_order_id', 'CO-201'),
    ('governed_request_id', 'EIF-301'),
    ('selected_option_iri', 'urn:eif:option:two'),
    ('affected_revision_iri', 'urn:eif:revision:two'),
    ('configuration_iri', 'urn:eif:config:two'),
    ('handoff_digest', 'b' * 64),
])
def test_provider_scope_must_match_every_retained_binding(authoritative_approval, field, value):
    scope, payload, _ = authoritative_approval
    payload['scope'][field] = value
    with pytest.raises(ProviderApprovalRejected):
        verify_provider_approval('approval-100', scope)


@pytest.mark.parametrize('field,value', [
    ('decision', 'revoked'), ('decision', True),
    ('stage', 'D7'), ('action', 'verify_effectiveness'),
    ('approval_id', 'approval-200'), ('provider_revision', ''), ('approved_by', ''),
    ('approved_at', '2020-10-04T10:00:00'), ('approved_at', '2199-10-04T10:00:00Z'),
    ('unexpected_payload', {'approved': True}),
])
def test_provider_response_must_be_finalized_and_typed(authoritative_approval, field, value):
    scope, payload, _ = authoritative_approval
    payload[field] = deepcopy(value)
    with pytest.raises(ProviderApprovalRejected):
        verify_provider_approval('approval-100', scope)


@pytest.mark.parametrize('status,outcome', [
    (302, ProviderApprovalUnavailable), (403, ProviderApprovalUnavailable),
    (404, ProviderApprovalRejected), (410, ProviderApprovalRejected),
    (503, ProviderApprovalUnavailable),
])
def test_provider_approval_errors_never_issue_a_receipt(authoritative_approval, monkeypatch, status, outcome):
    scope, _, _ = authoritative_approval

    def error(method, endpoint, **_):
        return httpx.Response(status, request=httpx.Request(method, endpoint))

    monkeypatch.setattr(peer_http, 'peer_response', error)
    with pytest.raises(outcome):
        verify_provider_approval('approval-100', scope)


@pytest.mark.parametrize('defect', [None, 'wrong_digest', 'wrong_case', 'pending', 'no_timezone'])
def test_outcome_delivery_checks_configured_provider_readback(authoritative_approval, monkeypatch, defect):
    monkeypatch.setenv('OSLC_OUTCOME_RECEIPT_PROVIDER_ID', 'sandbox-plm')
    monkeypatch.setenv('OSLC_OUTCOME_RECEIPT_COLLECTION_PATH', 'api/v1/outcome-receipts')
    scope = OutcomeDeliveryScope(source_provider_id='sandbox-plm', source_change_id=None,
                                 source_issue_id='ISSUE-100', decision_run_id='goal-123',
                                 corrective_order_id='urn:eif:change-order:one', outcome_digest='c' * 64)
    payload = {'receipt_id': 'receipt-10', 'status': 'recorded', 'provider_revision': 'issue-v10',
               'received_at': '2025-01-01T00:00:00Z', 'scope': scope.model_dump()}
    if defect == 'wrong_digest':
        payload['scope']['outcome_digest'] = 'a' * 64
    if defect == 'wrong_case':
        payload['scope']['source_issue_id'] = 'ISSUE-200'
    if defect == 'pending':
        payload['status'] = 'pending'
    if defect == 'no_timezone':
        payload['received_at'] = '2025-01-01T00:00:00'

    def read(method, endpoint, *, headers, **kwargs):
        assert method == 'GET'
        assert endpoint == 'https://plm.example.test/sandbox/api/v1/outcome-receipts/receipt-10'
        assert headers['Authorization'] == 'Bearer fixture-service-credential'
        return httpx.Response(200, json=payload, request=httpx.Request(method, endpoint))

    monkeypatch.setattr(peer_http, 'peer_response', read)
    if defect:
        with pytest.raises(ProviderApprovalRejected):
            verify_outcome_receipt('receipt-10', scope)
    else:
        assert verify_outcome_receipt('receipt-10', scope) == {**payload, 'evidence_digest': digest(payload)}
