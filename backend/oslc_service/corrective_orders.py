"""Corrective orders for a reviewed D5 selection. OSLC owns the order and signoffs."""
from copy import deepcopy
import os
from datetime import datetime, timezone
from typing import Literal
from urllib.parse import quote
from uuid import NAMESPACE_URL, uuid5

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.eif_platform.approval_matrix import order_valid
from backend.eif_platform.authorization import graph_read_identity, service_write_identity
from backend.eif_platform.bridge_contract import digest
from backend.eif_platform.change_requests import event
from backend.eif_platform.network import service_bearer_headers
from backend.eif_platform.project_approval import review_actor
from backend.eif_platform.resource_identity import identify
from backend.eif_platform.service_urls import service_url
from backend.mesh_store import PostgresRegistry

from .correction_evidence import order_identity, verify_implementation
from .correction_closure import later_stage_view, router as closure_router
from .provider_approvals import (
    ApprovalId, CorrectionApprovalScope, OutcomeDeliveryScope, ProviderApprovalRejected,
    ProviderApprovalUnavailable, Sha256, verify_outcome_receipt, verify_provider_approval,
)

router = APIRouter(prefix='/api/v1/change-control/corrective-orders', tags=['Corrective Change Orders'])
store = PostgresRegistry('corrective_change_orders_v1')


class CorrectionOrderCommand(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    action: Literal['prepare', 'accept', 'authorize']
    expected_revision: int = Field(ge=0)


class ImplementationEvidenceCommand(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    expected_revision: int = Field(ge=1)
    actual_work_iri: str = Field(max_length=1024, pattern=r'^(https?://|urn:)\S+$')
    effectiveness_result_iri: str = Field(max_length=1024, pattern=r'^(https?://|urn:)\S+$')


def read_handoff(run_id):
    root = service_url('AGENTIC_SERVICE_URL', 'http://127.0.0.1:8012/api/v1').rstrip('/')
    if not root.endswith('/api/v1'):
        root += '/api/v1'
    endpoint = f'{root}/plm-decisions/goals/{quote(run_id, safe="")}/correction-handoff'
    try:
        with httpx.Client(timeout=35, trust_env=False, follow_redirects=False) as client:
            result = client.get(endpoint, headers=service_bearer_headers(
                'CHANGE_CONTROL_READ_TOKEN', service_name='Corrective order evidence', endpoint=endpoint))
            result.raise_for_status()
            handoff = result.json()
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in {404, 409}:
            raise HTTPException(409, 'Reverify and record the selected correction in Agent Control') from exc
        raise HTTPException(503, 'Agent Control could not verify the corrective scope') from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(503, 'Agent Control could not verify the corrective scope') from exc
    if (not isinstance(handoff, dict) or handoff.get('decision_run_id') != run_id
            or handoff.get('status') != 'awaiting_correction_authorization'
            or not handoff.get('governed_request_id') or not handoff.get('change_request_number')
            or not handoff.get('handoff_digest')):
        raise HTTPException(409, 'The retained decision does not identify the exact corrective scope')
    return handoff


def _view(change):
    if change is None:
        return {'order': None}
    order = change.get('order') or {}
    provider_approval = change.get('provider_approval')
    if change['plan_digest'] != digest(change['plan']) or (
            change['state'] == 'authorized' and (
                not (_provider_order_valid(change) if provider_approval else order_valid(change))
                or order.get('plan_digest') != change['plan_digest'])):
        raise HTTPException(409, 'The corrective order scope or approval record could not be verified')
    implementation = change.get('implementation')
    if implementation:
        unsigned = {key: value for key, value in implementation.items() if key != 'evidence_digest'}
        if (change['state'] != 'authorized' or implementation['plan_digest'] != change['plan_digest']
                or implementation['evidence_digest'] != digest(unsigned)
                or implementation['order_iri'] != order_identity(order)):
            raise HTTPException(409, 'The retained D6 receipt could not be verified')
    return {'order': {
        **later_stage_view(change),
        **({'order_iri': order_identity(order)} if order.get('order_uuid') else {}),
        **({'implementation': implementation} if implementation else {}),
        **({'provider_approval': provider_approval} if provider_approval else {}),
        'state': change['state'], 'revision': change['revision'], 'plan_digest': change['plan_digest'],
        'correction_id': change['request_id'], 'parent_change_request_number': change['plan']['change_request_number'],
        'issued_order_number': order.get('order_number'), 'authorized_by': order.get('authorized_by'),
    }}


@router.get('/{run_id}', dependencies=[Depends(graph_read_identity)])
def correction_order_status(run_id: str):
    return _view(store.get('decision:' + run_id))


@router.post('/{run_id}')
def correction_order_command(run_id: str, payload: CorrectionOrderCommand, request: Request):
    role = {'prepare': 'decision_reviewer', 'accept': 'evidence_reviewer',
            'authorize': 'release_authorizer'}[payload.action]
    actor = review_actor(request, 'DATA_JOB_APPROVAL_TOKEN', role)
    return apply_command(run_id, payload, actor, read_handoff(run_id))


def apply_command(run_id, payload, actor, handoff):
    decision_key = 'decision:' + run_id
    parent_key = 'parent:' + handoff['governed_request_id']
    scope_digest = digest(handoff)
    with store.advisory_lock(parent_key) as acquired:
        if not acquired:
            raise HTTPException(409, 'The corrective order is being updated; refresh and retry')
        change = deepcopy(store.get(decision_key))
        if change and change['plan_digest'] != scope_digest:
            raise HTTPException(409, 'The corrective scope changed after preparation')
        if payload.action == 'prepare':
            if change:
                return _view(change)
            if payload.expected_revision != 0 or store.get(parent_key):
                raise HTTPException(409, 'This change request already has a corrective order in review')
            identifier = str(uuid5(NAMESPACE_URL, 'eif:corrective-order:' + handoff['governed_request_id']))
            change = {'request_id': identifier, 'requested_by': actor, 'revision': 0, 'state': 'submitted',
                      'history': [], 'order': None, 'plan': handoff, 'plan_digest': scope_digest}
            event(change, 'submit', actor, 'Prepare the selected correction for review')
        else:
            expected = {'accept': 'submitted', 'authorize': 'accepted'}[payload.action]
            if not change or change['revision'] != payload.expected_revision or change['state'] != expected:
                raise HTTPException(409, 'The corrective order state changed; refresh before signing')
            change['state'] = 'accepted' if payload.action == 'accept' else 'authorized'
            if payload.action == 'authorize':
                change['order'] = {'order_id': change['request_id'], 'operation': 'implement_selected_correction',
                                   'authorized_by': actor, 'plan_digest': scope_digest}
            event(change, payload.action, actor, 'Review the retained D5 corrective scope')
            if change['state'] == 'authorized':
                identity = identify('CO', 'corrective_orders', change['request_id'], name='Implement selected correction')
                change['order'].update(order_number=identity['number'], order_uuid=identity['object_id'])
        change['updated_at'] = datetime.now(timezone.utc).isoformat()
        result = _view(change)
        store.put_many({decision_key: change, parent_key: {'decision_run_id': run_id}})
        return result


@router.post('/{run_id}/implementation-evidence')
def record_implementation(run_id: str, payload: ImplementationEvidenceCommand, request: Request):
    actor = review_actor(request, 'DATA_JOB_APPROVAL_TOKEN', 'evidence_reviewer')
    key = 'decision:' + run_id
    change = store.get(key)
    if not change or change['state'] != 'authorized':
        raise HTTPException(409, 'Authorize the corrective order before recording D6 evidence')
    parent_key = 'parent:' + change['plan']['governed_request_id']
    with store.advisory_lock(parent_key) as acquired:
        if not acquired:
            raise HTTPException(409, 'The corrective order is being updated; refresh and retry')
        change = deepcopy(store.get(key))
        _view(change)
        retained = change.get('implementation')
        if retained:
            if (retained['actual_work_iri'], retained['effectiveness_result_iri']) == (
                    payload.actual_work_iri, payload.effectiveness_result_iri):
                return _view(change)
            raise HTTPException(409, 'D6 evidence is already retained for this corrective order')
        if change['revision'] != payload.expected_revision:
            raise HTTPException(409, 'The corrective order state changed; refresh before recording evidence')
        if payload.actual_work_iri == payload.effectiveness_result_iri:
            raise HTTPException(422, 'Provide separate work and QM effectiveness records')
        receipt = verify_implementation(change, payload.actual_work_iri, payload.effectiveness_result_iri, actor)
        change['implementation'] = receipt
        event(change, 'verify_implementation', actor, 'Verified actual work and QM effectiveness evidence')
        change['updated_at'] = receipt['verified_at']
        result = _view(change)
        store.put(key, change)
        return result


class ProviderOrderCommand(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    approval_id: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$')
    external_order_id: str = Field(min_length=1, max_length=1024)


def _approval_scope(handoff, external_order_id):
    fields = {key: handoff.get(key) for key in CorrectionApprovalScope.model_fields if key != 'external_order_id'}
    return CorrectionApprovalScope(external_order_id=external_order_id, **fields)


def _provider_order_valid(change):
    proof = change.get('provider_approval') or {}
    order = change.get('order') or {}
    expected_digest = digest({key: value for key, value in proof.items() if key != 'evidence_digest'})
    try:
        scope = _approval_scope(change['plan'], order.get('external_order_id')).model_dump()
    except ValidationError:
        return False
    return (proof.get('scope') == scope and proof.get('evidence_digest') == expected_digest
            and proof.get('action') == 'authorize_correction' and proof.get('decision') == 'approved'
            and proof.get('stage') == 'D6' and proof.get('approved_at') == order.get('authorized_at')
            and proof.get('approved_by') == order.get('authorized_by')
            and order.get('operation') == 'implement_selected_correction'
            and order.get('order_id') == change['request_id'] and order.get('order_uuid'))


@router.post('/{run_id}/provider-authorization')
def record_provider_authorization(run_id: str, payload: ProviderOrderCommand, request: Request):
    if os.getenv('AUTH_MODE', 'token').lower() == 'disabled':
        raise HTTPException(403, 'Provider approval requires authenticated event access')
    actor = service_write_identity(request, token_env='SPEED_EVENT_TOKEN', default_actor='plm-event')
    handoff = read_handoff(run_id)
    try:
        scope = _approval_scope(handoff, payload.external_order_id)
        approval = verify_provider_approval(payload.approval_id, scope)
    except ProviderApprovalUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except (ProviderApprovalRejected, ValidationError) as exc:
        raise HTTPException(409, 'The provider approval could not be verified for this corrective order') from exc
    return _retain_provider_order(run_id, handoff, approval, actor)


def _retain_provider_order(run_id, handoff, approval, actor):
    key = 'decision:' + run_id
    parent_key = 'parent:' + handoff['governed_request_id']
    with store.advisory_lock(parent_key) as acquired:
        if not acquired:
            raise HTTPException(409, 'The corrective order is being updated; refresh and retry')
        current = store.get(key)
        if current:
            if current.get('provider_approval') == approval and current.get('plan') == handoff:
                return _view(current)
            raise HTTPException(409, 'This case already has a different corrective approval path')
        if store.get(parent_key):
            raise HTTPException(409, 'This change request already has a corrective order')
        identifier = str(uuid5(NAMESPACE_URL, 'eif:corrective-order:' + handoff['governed_request_id']))
        identity = identify('CO', 'corrective_orders', identifier, name='Implement selected correction')
        scope_digest = digest(handoff)
        change = {
            'request_id': identifier, 'requested_by': actor, 'state': 'authorized', 'revision': 0,
            'history': [], 'plan': handoff, 'plan_digest': scope_digest, 'provider_approval': approval,
            'order': {'order_id': identifier, 'operation': 'implement_selected_correction', 'plan_digest': scope_digest,
                      'order_number': identity['number'], 'order_uuid': identity['object_id'],
                      'external_order_id': approval['scope']['external_order_id'],
                      'authorized_by': approval['approved_by'], 'authorized_at': approval['approved_at']},
        }
        event(change, 'provider_authorize', actor, 'Retained the originating PLM approval')
        change['updated_at'] = change['history'][-1]['at']
        result = _view(change)
        store.put_many({key: change, parent_key: {'decision_run_id': run_id}})
        return result


class OutcomeAcknowledgment(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    receipt_id: ApprovalId
    outcome_digest: Sha256


def _outcome_document(change):
    if not change:
        raise HTTPException(404, 'Corrective order was not found')
    order = _view(change)['order']
    plan = change['plan']
    document = {
        'schema_version': 'eif.corrective-outcome.v1', 'corrective_order': order,
        'source_provider_id': plan.get('source_provider_id'), 'source_change_id': plan.get('source_change_id'),
        'source_issue_id': plan.get('source_issue_id'), 'decision_run_id': plan['decision_run_id'],
        'selected_option_iri': plan.get('selected_option_iri'),
        'affected_revision_iri': plan.get('affected_revision_iri'), 'configuration_iri': plan.get('configuration_iri'),
    }
    return {**document, 'outcome_digest': digest(document)}


def _delivery_key(outcome):
    return f"delivery:{outcome['decision_run_id']}:{outcome['outcome_digest']}"


def _delivery_scope(outcome):
    try:
        scope = OutcomeDeliveryScope(
            source_provider_id=outcome['source_provider_id'], source_change_id=outcome['source_change_id'],
            source_issue_id=outcome['source_issue_id'], decision_run_id=outcome['decision_run_id'],
            corrective_order_id=outcome['corrective_order'].get('order_iri'), outcome_digest=outcome['outcome_digest'],
        )
    except ValidationError as exc:
        raise HTTPException(409, 'The outcome lacks a verifiable provider and corrective order') from exc
    if not (scope.source_change_id or scope.source_issue_id):
        raise HTTPException(409, 'The outcome lacks a retained source change or issue')
    return scope


def _outcome_with_delivery(outcome):
    delivery = {'method': 'authenticated_pull', 'provider_acknowledgment': 'unverified'}
    receipt = store.get(_delivery_key(outcome))
    if receipt:
        proof = {key: value for key, value in receipt.items() if key != 'evidence_digest'}
        if (receipt.get('scope') != _delivery_scope(outcome).model_dump()
                or receipt.get('status') != 'recorded' or receipt.get('evidence_digest') != digest(proof)):
            raise HTTPException(409, 'The retained provider delivery receipt could not be verified')
        delivery.update(provider_acknowledgment='verified', receipt=receipt)
    return {**outcome, 'delivery': delivery}


def _provider_outcome_change(run_id, request):
    if os.getenv('AUTH_MODE', 'token').lower() == 'disabled':
        raise HTTPException(403, 'Provider outcome access requires authentication')
    actor = service_write_identity(request, token_env='SPEED_EVENT_TOKEN', default_actor='plm-event')
    configured_actor = os.getenv('OSLC_OUTCOME_RECEIPT_ACTOR', '').strip()
    configured_provider = os.getenv('OSLC_OUTCOME_RECEIPT_PROVIDER_ID', '').strip()
    if (os.getenv('OSLC_REMOTE_ENABLED', '').strip().lower() != 'true' or not configured_actor
            or not configured_provider or not os.getenv('OSLC_OUTCOME_RECEIPT_COLLECTION_PATH', '').strip()):
        raise HTTPException(503, 'Provider outcome access is disabled')
    change = store.get('decision:' + run_id)
    if actor != configured_actor or not change or change['plan'].get('source_provider_id') != configured_provider:
        raise HTTPException(404, 'Corrective order was not found')
    return change


@router.get('/{run_id}/outcome', dependencies=[Depends(graph_read_identity)])
def correction_outcome(run_id: str):
    return _outcome_with_delivery(_outcome_document(store.get('decision:' + run_id)))


@router.get('/{run_id}/provider-outcome')
def provider_correction_outcome(run_id: str, request: Request):
    outcome = _outcome_document(_provider_outcome_change(run_id, request))
    _delivery_scope(outcome)
    return _outcome_with_delivery(outcome)


@router.post('/{run_id}/provider-outcome/acknowledgment')
def record_outcome_acknowledgment(run_id: str, payload: OutcomeAcknowledgment, request: Request):
    change = _provider_outcome_change(run_id, request)
    outcome = _outcome_document(change)
    if payload.outcome_digest != outcome['outcome_digest']:
        raise HTTPException(409, 'Retrieve the current corrective outcome before acknowledging it')
    scope = _delivery_scope(outcome)
    try:
        receipt = verify_outcome_receipt(payload.receipt_id, scope)
    except ProviderApprovalUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except ProviderApprovalRejected as exc:
        raise HTTPException(409, 'The provider receipt could not be verified for this outcome') from exc

    parent_key = 'parent:' + change['plan']['governed_request_id']
    with store.advisory_lock(parent_key) as acquired:
        if not acquired:
            raise HTTPException(409, 'The corrective order is being updated; refresh and retry')
        current = _outcome_document(store.get('decision:' + run_id))
        if current['outcome_digest'] != scope.outcome_digest:
            raise HTTPException(409, 'The corrective outcome changed during receipt verification')
        key = _delivery_key(current)
        retained = store.get(key)
        if retained and retained != receipt:
            raise HTTPException(409, 'This outcome already has a different provider receipt')
        if not retained:
            store.put(key, receipt)
        return _outcome_with_delivery(current)


router.include_router(closure_router)
