"""Govern scoped prevention and 8D closure after verified corrective work."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import NAMESPACE_URL, uuid5

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from backend.depo_platform.approval_matrix import order_valid
from backend.depo_platform.bridge_contract import digest
from backend.depo_platform.change_requests import event
from backend.depo_platform.project_approval import review_actor
from backend.depo_platform.resource_identity import identify

from .correction_evidence import DEC, _evidence_mode, _literal, _resource, _timestamp, order_identity, verify_implementation

router = APIRouter()
IRI = Annotated[str, Field(max_length=1024, pattern=r'^(https?://|urn:)\S+$')]


class PreventionCommand(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    action: Literal['prepare', 'accept', 'authorize']
    expected_revision: int = Field(ge=1)
    prevention_plan_iri: IRI | None = None
    control_iri: IRI | None = None


class PreventionEvidenceCommand(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    expected_revision: int = Field(ge=1)
    prevention_record_iri: IRI


class ClosureCommand(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    expected_revision: int = Field(ge=1)
    lesson_iri: IRI


def _verify_digest(value, field):
    return value.get(field) == digest({key: item for key, item in value.items() if key != field})


def _with_digest(value):
    return {**value, 'evidence_digest': digest(value)}


def _implementation(change):
    result = change.get('implementation') or {}
    if not _verify_digest(result, 'evidence_digest') or result.get('status') != 'effective':
        raise HTTPException(409, 'Verify effectiveness at D6 before proceeding')
    return result


def _check_implementation(change, retained, actor):
    current = verify_implementation(change, retained['actual_work_iri'], retained['effectiveness_result_iri'], actor)
    pinned = ('status', 'work_publication_revision', 'result_publication_revision', 'completed_at', 'observed_at')
    if (any(current[key] != retained[key] for key in pinned)
            or current.get('evidence_mode', 'source') != retained.get('evidence_mode', 'source')):
        raise HTTPException(409, 'The D6 evidence changed after verification')


def _scope(change, implementation):
    plan = change['plan']
    return {
        'correctiveOrder': order_identity(change['order']),
        'changeRequest': plan['source_change_id'],
        'option': plan['selected_option_iri'],
        'applicableRevision': plan['affected_revision_iri'],
        'configuration': plan['configuration_iri'],
        'effectivenessResult': implementation['effectiveness_result_iri'],
    }


def _published_version(iri, kind, links, implementation):
    version, properties = _resource(iri, {DEC + kind}, links)
    if _evidence_mode(properties) != implementation.get('evidence_mode', 'source'):
        raise HTTPException(409, 'D6, prevention and closure evidence must use the same evidence mode')
    return version, properties


def _plan_version(plan_iri, control_iri, change, implementation):
    version, fields = _published_version(
        plan_iri, 'PreventionPlan', {**_scope(change, implementation), 'updatedControl': control_iri}, implementation,
    )
    if _literal(fields, 'preventionScope') != 'same_change_request':
        raise HTTPException(409, 'Use a linked Change Request for expanded prevention scope')
    return version


def _check_plan(prevention, change, implementation):
    plan = prevention['plan']
    if plan['plan_publication_revision'] != _plan_version(
        plan['prevention_plan_iri'], plan['control_iri'], change, implementation,
    ):
        raise HTTPException(409, 'The prevention plan changed after review; reopen the prevention change')


def _authorization_time(prevention):
    for row in reversed(prevention['history']):
        if row['action'] == 'authorize' and row.get('stage_complete') is True:
            return row['at']
    raise HTTPException(409, 'Verify the recorded prevention authorization')


def _verify_prevention(change, prevention, record_iri, actor, implementation):
    plan = prevention['plan']
    order = prevention['order']
    links = {
        **_scope(change, implementation),
        'preventionOrder': order_identity(order),
        'preventionPlan': plan['prevention_plan_iri'],
        'updatedControl': plan['control_iri'],
    }
    version, fields = _published_version(record_iri, 'PreventionControlUpdate', links, implementation)
    implemented_at = _literal(fields, 'implementedAt')
    now = datetime.now(timezone.utc)
    if not _timestamp(_authorization_time(prevention)) <= _timestamp(implemented_at) <= now:
        raise HTTPException(409, 'The control update must follow prevention authorization')
    return _with_digest({
        'record_iri': record_iri, 'publication_revision': version, 'implemented_at': implemented_at,
        'verified_by': actor, 'verified_at': now.isoformat(), 'plan_digest': prevention['plan_digest'],
    })


def later_stage_view(change):
    prevention = change.get('prevention')
    if not prevention:
        if change.get('closure'):
            raise HTTPException(409, 'The 8D closure record could not be verified')
        return {}
    implementation = _implementation(change)
    plan = prevention['plan']
    order = prevention.get('order') or {}
    if (prevention['plan_digest'] != digest(plan)
            or plan['implementation_digest'] != implementation['evidence_digest']
            or (prevention['state'] == 'authorized' and (
                not isinstance(prevention.get('approval_matrix'), dict) or not order_valid(prevention)
                or order.get('plan_digest') != prevention['plan_digest']
                or order.get('order_id') != prevention['request_id']
                or order.get('operation') != 'prevent_recurrence' or not order.get('order_uuid')
                or order.get('order_uuid') == change['order']['order_uuid']))):
        raise HTTPException(409, 'The retained prevention order could not be verified')
    receipt = prevention.get('evidence')
    if receipt and (prevention['state'] != 'authorized' or not _verify_digest(receipt, 'evidence_digest')
                    or receipt['plan_digest'] != prevention['plan_digest']):
        raise HTTPException(409, 'The retained prevention evidence could not be verified')
    current = {'prevention': {
        'state': prevention['state'], 'prevention_plan_iri': plan['prevention_plan_iri'],
        'control_iri': plan['control_iri'], 'issued_order_number': order.get('order_number'),
        'order_iri': order_identity(order) if order.get('order_uuid') else None,
        **({key: receipt[key] for key in ('record_iri', 'verified_by', 'verified_at', 'publication_revision')}
           if receipt else {}),
    }}
    closure = change.get('closure')
    if closure:
        if (not receipt or not _verify_digest(closure, 'evidence_digest')
                or closure['implementation_digest'] != implementation['evidence_digest']
                or closure['prevention_digest'] != receipt['evidence_digest']):
            raise HTTPException(409, 'The 8D closure record could not be verified')
        current['closure'] = closure
    return current


@contextmanager
def _updating(run_id):
    from .corrective_orders import _view, store

    key = 'decision:' + run_id
    original = store.get(key)
    if not original or original['state'] != 'authorized':
        raise HTTPException(409, 'Authorize the corrective order before continuing to prevention')
    parent_key = 'parent:' + original['plan']['governed_request_id']
    with store.advisory_lock(parent_key) as acquired:
        if not acquired:
            raise HTTPException(409, 'The corrective order is being updated; refresh and retry')
        retained = store.get(key)
        if not retained or retained['state'] != 'authorized':
            raise HTTPException(409, 'The corrective order is no longer authorized')
        change = deepcopy(retained)
        _view(change)
        yield change
        if change != retained:
            store.put(key, change)


def _changed(change, revision):
    if change['revision'] != revision:
        raise HTTPException(409, 'The corrective order state changed; refresh before continuing')


def _record(change, action, actor, description):
    event(change, action, actor, description)
    change['updated_at'] = change['history'][-1]['at']


@router.post('/{run_id}/prevention')
def prevention_command(run_id: str, payload: PreventionCommand, request: Request):
    from .corrective_orders import _view

    role = {'prepare': 'decision_reviewer', 'accept': 'evidence_reviewer', 'authorize': 'release_authorizer'}[payload.action]
    actor = review_actor(request, 'DATA_JOB_APPROVAL_TOKEN', role)
    with _updating(run_id) as change:
        implementation = _implementation(change)
        prevention = change.get('prevention')
        if payload.action == 'prepare':
            if not payload.prevention_plan_iri or not payload.control_iri:
                raise HTTPException(422, 'Provide the published prevention plan and updated control identity')
            if payload.prevention_plan_iri == payload.control_iri:
                raise HTTPException(422, 'Provide separate prevention plan and updated control identities')
            if prevention:
                plan = prevention['plan']
                if (plan['prevention_plan_iri'], plan['control_iri']) == (payload.prevention_plan_iri, payload.control_iri):
                    return _view(change)
                raise HTTPException(409, 'This corrective order already has a retained prevention plan')
            _changed(change, payload.expected_revision)
            plan = {
                'prevention_plan_iri': payload.prevention_plan_iri,
                'control_iri': payload.control_iri,
                'plan_publication_revision': _plan_version(payload.prevention_plan_iri, payload.control_iri,
                                                           change, implementation),
                'implementation_digest': implementation['evidence_digest'],
            }
            identifier = str(uuid5(NAMESPACE_URL, 'eif:prevention-order:' + change['request_id']))
            prevention = {'request_id': identifier, 'requested_by': actor, 'revision': 0, 'state': 'submitted',
                          'plan': plan, 'plan_digest': digest(plan), 'history': [], 'order': None}
            event(prevention, 'submit', actor, 'Prepare recurrence prevention for review')
            change['prevention'] = prevention
        else:
            if payload.prevention_plan_iri or payload.control_iri:
                raise HTTPException(422, 'Review the retained prevention scope')
            _changed(change, payload.expected_revision)
            expected = 'submitted' if payload.action == 'accept' else 'accepted'
            if not prevention or prevention['state'] != expected:
                raise HTTPException(409, 'The prevention state changed; refresh before signing')
            _check_plan(prevention, change, implementation)
            prevention['state'] = 'accepted' if payload.action == 'accept' else 'authorized'
            if payload.action == 'authorize':
                _check_implementation(change, implementation, actor)
                prevention['order'] = {'order_id': prevention['request_id'], 'operation': 'prevent_recurrence',
                                       'authorized_by': actor, 'plan_digest': prevention['plan_digest']}
            event(prevention, payload.action, actor, 'Review the retained recurrence prevention scope')
            if prevention['state'] == 'authorized':
                identity = identify('CO', 'prevention_orders', prevention['request_id'], name='Prevent recurrence')
                if identity['object_id'] == change['order']['order_uuid']:
                    raise HTTPException(409, 'The prevention authorization must be separate from the corrective order')
                prevention['order'].update(order_number=identity['number'], order_uuid=identity['object_id'])
        _record(change, 'prevention_' + payload.action, actor, 'Updated recurrence prevention review')
        return _view(change)


@router.post('/{run_id}/prevention-evidence')
def record_prevention(run_id: str, payload: PreventionEvidenceCommand, request: Request):
    from .corrective_orders import _view

    actor = review_actor(request, 'DATA_JOB_APPROVAL_TOKEN', 'evidence_reviewer')
    with _updating(run_id) as change:
        implementation = _implementation(change)
        prevention = change.get('prevention')
        if not prevention or prevention['state'] != 'authorized':
            raise HTTPException(409, 'Authorize a separate prevention order before recording its evidence')
        retained = prevention.get('evidence')
        if retained:
            if retained['record_iri'] == payload.prevention_record_iri:
                return _view(change)
            raise HTTPException(409, 'This prevention order already has retained evidence')
        _changed(change, payload.expected_revision)
        if payload.prevention_record_iri in {prevention['plan']['prevention_plan_iri'],
                                            prevention['plan']['control_iri'],
                                            implementation['actual_work_iri'], implementation['effectiveness_result_iri']}:
            raise HTTPException(422, 'Provide the separate published control-update record')
        _check_plan(prevention, change, implementation)
        prevention['evidence'] = _verify_prevention(change, prevention, payload.prevention_record_iri, actor, implementation)
        _record(change, 'verify_prevention', actor, 'Verified the published control update')
        return _view(change)


@router.post('/{run_id}/closure')
def close_case(run_id: str, payload: ClosureCommand, request: Request):
    from .corrective_orders import _view

    actor = review_actor(request, 'DATA_JOB_APPROVAL_TOKEN', 'release_authorizer')
    with _updating(run_id) as change:
        implementation = _implementation(change)
        prevention = change.get('prevention') or {}
        receipt = prevention.get('evidence')
        if not receipt:
            raise HTTPException(409, 'Verify prevention evidence before closing the case')
        if change.get('closure'):
            if change['closure']['lesson_iri'] == payload.lesson_iri:
                return _view(change)
            raise HTTPException(409, 'This case already has a retained closure')
        _changed(change, payload.expected_revision)
        if payload.lesson_iri in {receipt['record_iri'], prevention['plan']['prevention_plan_iri'],
                                  prevention['plan']['control_iri'], implementation['actual_work_iri'],
                                  implementation['effectiveness_result_iri']}:
            raise HTTPException(422, 'Provide the separate published lesson record')
        _check_implementation(change, implementation, actor)
        _check_plan(prevention, change, implementation)
        current_prevention = _verify_prevention(change, prevention, receipt['record_iri'], actor, implementation)
        if any(current_prevention[key] != receipt[key] for key in ('publication_revision', 'implemented_at')):
            raise HTTPException(409, 'The prevention evidence changed after verification')
        links = {
            **_scope(change, implementation), 'preventionOrder': order_identity(prevention['order']),
            'preventionRecord': receipt['record_iri'],
        }
        revision, fields = _published_version(payload.lesson_iri, 'ClosureLesson', links, implementation)
        lesson = _literal(fields, 'lessonSummary')
        if len(lesson) > 2000:
            raise HTTPException(409, 'The closure lesson summary exceeds 2,000 characters')
        change['closure'] = _with_digest({
            'status': 'closed', 'lesson_iri': payload.lesson_iri, 'lesson_publication_revision': revision,
            'lesson_summary': lesson,
            'closed_by': actor, 'closed_at': datetime.now(timezone.utc).isoformat(),
            'evidence_mode': implementation.get('evidence_mode', 'source'),
            'implementation_digest': implementation['evidence_digest'], 'prevention_digest': receipt['evidence_digest'],
        })
        _record(change, 'close_8d', actor, 'Closed the case with verified effectiveness, prevention and lesson records')
        return _view(change)
