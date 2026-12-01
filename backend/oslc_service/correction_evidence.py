"""Source-backed D6 evidence for an exact authorized corrective scope."""
from datetime import datetime, timezone
import json

from fastapi import HTTPException

from backend.depo_platform.bridge_contract import digest

DEC = 'https://depo.example.org/ceim/decision/1.0/'
QM_TEST_RESULT = 'http://open-services.net/ns/qm#TestResult'


def order_identity(order):
    return 'urn:eif:change-order:' + order['order_uuid']


def _resource(iri, required_types, links):
    from backend.Services.oslc_service import OSLCService

    try:
        record = OSLCService.get_resource('uri:' + iri, required_rdf_types=required_types)
    except ValueError as exc:
        raise HTTPException(409, 'The evidence identity is ambiguous') from exc
    except RuntimeError as exc:
        raise HTTPException(503, 'The published evidence store is unavailable') from exc
    properties = (record or {}).get('properties') or {}
    publication = properties.get('publication_revision')
    identities = (properties.get('uri'), properties.get('rdf_uri'), properties.get('iri'))
    asserted = properties.get('rdf_types') or []
    if (not record or iri not in identities or not publication
            or not isinstance(asserted, list) or not required_types.issubset(asserted)):
        raise HTTPException(409, 'Use a published record of the required evidence type')
    recorded_links = {}
    for row in record.get('outgoingLinks') or []:
        recorded_links.setdefault(row.get('predicate'), set()).add(row.get('targetUriIdentity'))
    if any(recorded_links.get(DEC + term) != {target} for term, target in links.items()):
        raise HTTPException(409, 'The evidence does not match the authorized correction and affected scope')
    try:
        literals = json.loads(properties['rdf_properties'])
        if not isinstance(literals, dict):
            raise ValueError
    except (KeyError, ValueError, TypeError) as exc:
        raise HTTPException(409, 'The published record has incomplete evidence fields') from exc
    return publication, literals


def _literal(properties, name):
    values = properties.get(DEC + name)
    if (not isinstance(values, list) or len(values) != 1 or not isinstance(values[0], dict)
            or not isinstance(values[0].get('value'), str) or not values[0]['value'].strip()):
        raise HTTPException(409, 'The published record has a missing or ambiguous ' + name)
    return values[0]['value']


def _evidence_mode(properties):
    if DEC + 'evidenceMode' not in properties:
        return 'source'
    mode = _literal(properties, 'evidenceMode')
    if mode not in {'source', 'demonstration'}:
        raise HTTPException(409, 'The evidence mode must be source or demonstration')
    return mode


def _timestamp(value):
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            raise ValueError
        return parsed
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(409, 'D6 timestamps must identify a date, time and time zone') from exc


def verify_implementation(change, actual_work_iri, effectiveness_result_iri, actor):
    plan = change['plan']
    order = change['order']
    authorized_at = ((change.get('provider_approval') or {}).get('approved_at')
                     or next((row['at'] for row in reversed(change['history'])
                              if row['action'] == 'authorize' and row.get('stage_complete') is True), None))
    if not authorized_at:
        raise HTTPException(409, 'No completed authorization was retained for this corrective order')
    links = {
        'correctiveOrder': order_identity(order), 'changeRequest': plan['source_change_id'],
        'option': plan['selected_option_iri'], 'applicableRevision': plan['affected_revision_iri'],
        'configuration': plan['configuration_iri'],
    }
    work_publication, work = _resource(actual_work_iri, {DEC + 'ActualWorkRecord'}, links)
    result_links = {**links, 'implementationRecord': actual_work_iri}
    result_publication, result = _resource(effectiveness_result_iri,
                                           {QM_TEST_RESULT, DEC + 'EffectivenessResult'}, result_links)
    evidence_mode = _evidence_mode(work)
    if _evidence_mode(result) != evidence_mode:
        raise HTTPException(409, 'Actual work and effectiveness records must use the same evidence mode')
    completed = _literal(work, 'completedAt')
    observed = _literal(result, 'observedAt')
    outcome = _literal(result, 'effectivenessVerdict')
    now = datetime.now(timezone.utc)
    if not _timestamp(authorized_at) <= _timestamp(completed) <= _timestamp(observed) <= now:
        raise HTTPException(409, 'Work must follow authorization and the effectiveness test must follow the work')
    if outcome not in {'effective', 'ineffective'}:
        raise HTTPException(409, 'The QM result must record an effective or ineffective verdict')
    evidence = {
        'status': outcome, 'evidence_mode': evidence_mode, 'actual_work_iri': actual_work_iri,
        'effectiveness_result_iri': effectiveness_result_iri,
        'work_publication_revision': work_publication, 'result_publication_revision': result_publication,
        'completed_at': completed, 'observed_at': observed, 'order_iri': links['correctiveOrder'],
        'plan_digest': change['plan_digest'], 'verified_by': actor, 'verified_at': now.isoformat(),
    }
    return {**evidence, 'evidence_digest': digest(evidence)}
