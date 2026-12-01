"""Verify approvals and delivery receipts against a configured PLM adapter."""
from datetime import datetime, timezone
import os
import re
from typing import Annotated, Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

from backend.depo_platform.bridge_contract import digest
from backend.depo_platform.service_urls import service_url
from .client import OSLCClient


class ProviderApprovalUnavailable(RuntimeError):
    """The customer adapter is unavailable or lacks deployment trust configuration."""


class ProviderApprovalRejected(ValueError):
    """The referenced provider approval cannot authorize the retained scope."""


ProviderId = Annotated[str, StringConstraints(pattern=r'^[a-z][a-z0-9-]{2,62}$')]
_APPROVAL_ID = r'^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$'
ApprovalId = Annotated[str, StringConstraints(pattern=_APPROVAL_ID)]
ScopeText = Annotated[str, StringConstraints(min_length=1, max_length=1024,
                                             pattern=r'^[^\s\x00-\x1f\x7f](?:[^\x00-\x1f\x7f]*[^\s\x00-\x1f\x7f])?$')]
Sha256 = Annotated[str, StringConstraints(pattern=r'^[a-f0-9]{64}$')]
_COLLECTION = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*)*')


class CorrectionApprovalScope(BaseModel):
    """Exact corrective scope assembled from the retained handoff and PLM order reference."""

    model_config = ConfigDict(strict=True, frozen=True, extra='forbid')
    source_provider_id: ProviderId
    source_change_id: ScopeText
    external_order_id: ScopeText
    governed_request_id: ScopeText
    selected_option_iri: ScopeText
    affected_revision_iri: ScopeText
    configuration_iri: ScopeText
    handoff_digest: Sha256


class _CorrectionApproval(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    approval_id: ApprovalId
    provider_revision: ScopeText
    approved_by: ScopeText
    approved_at: ScopeText
    stage: Literal['D6']
    action: Literal['authorize_correction']
    decision: Literal['approved']
    scope: CorrectionApprovalScope


class OutcomeDeliveryScope(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra='forbid')
    source_provider_id: ProviderId
    source_change_id: ScopeText | None
    source_issue_id: ScopeText | None
    decision_run_id: ScopeText
    corrective_order_id: ScopeText
    outcome_digest: Sha256


class _OutcomeReceipt(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    receipt_id: ApprovalId
    provider_revision: ScopeText
    received_at: ScopeText
    status: Literal['recorded']
    scope: OutcomeDeliveryScope


def _read_provider_record(reference, provider_id, *, provider_var, collection_var):
    if not isinstance(reference, str) or not re.fullmatch(_APPROVAL_ID, reference):
        raise ProviderApprovalRejected('Use an opaque provider record identifier')
    if os.getenv('OSLC_REMOTE_ENABLED', '').strip().lower() != 'true':
        raise ProviderApprovalUnavailable('The remote provider is disabled')
    provider = os.getenv(provider_var, '').strip()
    collection = os.getenv(collection_var, '').strip()
    if (not provider or not collection or len(collection) > 256 or not _COLLECTION.fullmatch(collection)):
        raise ProviderApprovalUnavailable('Configure a provider identity and a relative record collection')
    if provider != provider_id:
        raise ProviderApprovalRejected('The retained case belongs to a different provider')
    try:
        transport = OSLCClient()
        provider_url = service_url('OSLC_REMOTE_BASE_URL', '')
        if urlsplit(provider_url).scheme != 'https' or not transport.token:
            raise ValueError
    except (RuntimeError, ValueError) as exc:
        raise ProviderApprovalUnavailable('Configure the HTTPS provider and its service credential') from exc

    try:
        return transport._request(f'{collection}/{reference}', budget=15)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in {404, 410}:
            raise ProviderApprovalRejected('The provider record was not found') from exc
        raise ProviderApprovalUnavailable('The provider could not be contacted') from exc
    except (httpx.HTTPError, TimeoutError, RuntimeError) as exc:
        raise ProviderApprovalUnavailable('The provider could not be contacted') from exc
    except ValueError as exc:
        raise ProviderApprovalRejected('The provider response could not be verified') from exc


def _require_past_timestamp(value):
    timestamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if timestamp.tzinfo is None or timestamp > datetime.now(timezone.utc):
        raise ValueError


def verify_provider_approval(approval_id: str, scope: CorrectionApprovalScope) -> dict:
    """Read the authoritative provider approval and verify its exact scope."""
    if os.getenv('OSLC_PROVIDER_APPROVALS_ENABLED', '').strip().lower() != 'true':
        raise ProviderApprovalUnavailable('Provider approval verification is disabled')
    raw = _read_provider_record(approval_id, scope.source_provider_id,
                                provider_var='OSLC_APPROVAL_PROVIDER_ID',
                                collection_var='OSLC_APPROVAL_COLLECTION_PATH')

    try:
        approval = _CorrectionApproval.model_validate(raw)
        _require_past_timestamp(approval.approved_at)
    except (ValidationError, ValueError) as exc:
        raise ProviderApprovalRejected('The provider did not return a valid finalized approval') from exc

    if approval.approval_id != approval_id or approval.scope != scope:
        raise ProviderApprovalRejected('The provider approval does not match the retained corrective scope')
    receipt = approval.model_dump()
    return {**receipt, 'evidence_digest': digest(receipt)}


def verify_outcome_receipt(receipt_id: str, scope: OutcomeDeliveryScope) -> dict:
    """Read back the provider receipt for the exact outcome version."""
    raw = _read_provider_record(receipt_id, scope.source_provider_id,
                                provider_var='OSLC_OUTCOME_RECEIPT_PROVIDER_ID',
                                collection_var='OSLC_OUTCOME_RECEIPT_COLLECTION_PATH')
    try:
        receipt = _OutcomeReceipt.model_validate(raw)
        _require_past_timestamp(receipt.received_at)
    except (ValidationError, ValueError) as exc:
        raise ProviderApprovalRejected('The provider did not return a valid delivery receipt') from exc
    if receipt.receipt_id != receipt_id or receipt.scope != scope:
        raise ProviderApprovalRejected('The receipt does not match this outcome version')
    record = receipt.model_dump()
    return {**record, 'evidence_digest': digest(record)}
