"""Authorize and execute an exact retained Event Review scope."""
from copy import deepcopy
from datetime import datetime, timezone
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException

from backend.depo_platform.approval_matrix import order_valid
from backend.depo_platform.bridge_contract import digest
from backend.depo_platform.change_requests import REVIEW_ACTIONS, event
from backend.mesh_store import PostgresRegistry
from backend.oslc_service.notifications import retain_native_change
from . import event_jobs, run_records, speed_path

store = PostgresRegistry('event_processing_changes_v1')


def load(identifier):
    record = store.get(identifier)
    if not record:
        raise HTTPException(404, 'Event processing change was not found')
    return record


def save(identifier, record):
    record['updated_at'] = datetime.now(timezone.utc).isoformat()
    if isinstance(store, PostgresRegistry):
        retain_native_change(store, identifier, record, 'event_changes', identifier)
    else:
        store.put(identifier, deepcopy(record))


def valid(record):
    change = record.get('change_request') or {}
    order = change.get('order') or {}
    return (change.get('state') in {'authorized', 'executing', 'executed', 'needs_recovery'}
            and change.get('request_id') == record['request_id']
            and order.get('order_id') == record['request_id']
            and order.get('operation') == 'process_retained_events'
            and order.get('authorized_by')
            and order.get('plan_digest') == change.get('plan_digest') == digest(change['plan'])
            and order_valid(change))


def view(identifier):
    record = load(identifier)
    change = record['change_request']
    return {'preview_id': identifier, 'change_request': change, 'current_plan_digest': change['plan_digest'],
            'authorization_valid': bool(valid(record)), 'already_applied': change['state'] == 'executed',
            'scope': 'Process the approved event selection and workflow version.', 'scope_changed': False,
            'receipt': record.get('receipt')}


def propose(review_id, job_id, version, expected_digest, actor, configuration=None):
    scope = event_jobs.preview(review_id, job_id, version, expected_digest, actor, configuration)
    identifier = str(uuid5(NAMESPACE_URL, 'eif:event-processing:' + scope['scope_digest']))
    with store.advisory_lock(identifier) as acquired:
        if not acquired:
            raise HTTPException(409, 'Event change is busy')
        if not store.get(identifier):
            plan = {**scope, 'configuration_context': configuration}
            change = {'request_id': identifier, 'requested_by': actor, 'state': 'submitted', 'revision': 0,
                      'reason': 'Process retained engineering events', 'plan': plan, 'plan_digest': digest(plan),
                      'history': [], 'order': None}
            event(change, 'submit', actor, change['reason'])
            save(identifier, {'request_id': identifier, 'name': 'Process retained events', 'change_request': change})
        return view(identifier)


def check_scope(change):
    plan = change['plan']
    current = event_jobs.preview(plan['reconciliation_id'], plan['job_id'], plan['job_version'],
                                 plan['review_digest'], change['requested_by'], plan['configuration_context'])
    if current['scope_digest'] != plan['scope_digest']:
        raise HTTPException(409, 'Event processing scope changed; submit a new request')


def verify_retained_run(record, definition, payload, run):
    change = record['change_request']
    plan = change['plan']
    if (not valid(record) or change['state'] not in {'executing', 'needs_recovery'}
        or payload.get('event_change_id') != record['request_id']
        or payload.get('event_plan_digest') != change['plan_digest']
        or payload.get('event_intent_digest') != plan['event_intent_digest']
        or payload.get('event_review_id') != plan['reconciliation_id']
        or payload.get('artifact_ids') != plan['artifact_ids']
        or payload.get('configuration_id') != plan['configuration_id']
        or speed_path._digest(definition) != plan['workflow_digest']
        or run.get('run_id') != str(uuid5(NAMESPACE_URL, plan['event_intent_digest']))):
        raise HTTPException(409, 'Run input does not match the authorized event CO')
    if plan['configuration_id']:
        from .semantic_configuration import get_configuration
        if speed_path._digest(get_configuration(plan['configuration_id'])) != plan['configuration_digest']:
            raise HTTPException(409, 'Event configuration changed after authorization')


def command(identifier, payload, actor, correlation_id=''):
    with store.advisory_lock(identifier) as acquired:
        if not acquired:
            raise HTTPException(409, 'Event change is busy')
        record = load(identifier)
        change = record['change_request']
        action, state = payload.action, change['state']
        if (payload.expected_revision != change['revision'] or
                payload.expected_plan_digest != change['plan_digest']):
            raise HTTPException(409, 'Event change was updated; refresh it before signing')
        if action in REVIEW_ACTIONS and state in REVIEW_ACTIONS[action] and action != 'reconcile':
            if action in {'accept', 'authorize'}:
                check_scope(change)
            if action == 'reject' and not payload.reason.strip():
                raise HTTPException(422, 'Provide a return reason')
            change['state'] = {'accept': 'accepted', 'authorize': 'authorized', 'reject': 'rejected', 'cancel': 'cancelled'}[action]
            if action == 'authorize':
                change['order'] = {'order_id': identifier, 'plan_digest': change['plan_digest'],
                                   'operation': 'process_retained_events', 'authorized_by': actor}
            event(change, action, actor, payload.reason)
        elif action == 'execute' and state == 'authorized' and valid(record):
            check_scope(change)
            change['state'] = 'executing'
            event(change, action, actor, payload.reason)
            save(identifier, record)
            try:
                run = event_jobs.dispatch(record, correlation_id)
            except Exception:
                change['state'] = 'needs_recovery'
                event(change, 'dispatch_unverified', actor)
                save(identifier, record)
                raise
            record['receipt'] = {'run_id': run['run_id'], 'status': run['status']}
        elif action == 'reconcile' and state in {'executing', 'needs_recovery'} and valid(record):
            run_id = str(uuid5(NAMESPACE_URL, change['plan']['event_intent_digest']))
            run = run_records.get(run_id)
            if not run:
                check_scope(change)
                change['state'] = 'authorized'
            else:
                manifest = run.get('input_manifest') or {}
                if manifest.get('event_change_id') != identifier or manifest.get('event_plan_digest') != change['plan_digest']:
                    raise HTTPException(409, 'Retained run does not belong to this CO')
                review_id = change['plan']['reconciliation_id']
                with speed_path.reconciliations.advisory_lock('event-job:' + review_id) as review_lock:
                    if not review_lock:
                        raise HTTPException(409, 'Event review is busy')
                    review = speed_path.reconciliations.get(review_id)
                    if not review:
                        raise HTTPException(409, 'The retained event review is unavailable')
                    event_jobs.retain_binding(review, change, run)
                record['receipt'] = {'run_id': run_id, 'status': run['status']}
                if run['status'] in {'completed', 'quality_warning'}:
                    change['state'] = 'executed'
                elif run['status'] in {'failed', 'validation_failed', 'cancelled', 'timed_out'}:
                    change['state'] = 'needs_recovery'
            event(change, action, actor, payload.reason)
        else:
            raise HTTPException(409, 'The current event change state does not allow this action')
        save(identifier, record)
        return view(identifier)
