"""Change intelligence Phase 1 API: read-only change order and supplier event intake and resolution.

Extends the Computer OEM NPI module (see golden_config_routes). Resolution is deterministic and
reads PLM, ERP and MES data only; nothing is written back to a source system. The only records
kept are this module's own: received supplier events and analysis runs.

CI_ENABLED=false turns the routes off for an environment.
"""
from __future__ import annotations

import os
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from backend.eif_platform.authorization import graph_read_identity
from .golden_config_routes import PLUGIN_ROOT, _viewer

router = APIRouter(prefix='/api/v1/change-intelligence', tags=['change-intelligence'])
DATE = r'^\d{4}-\d{2}-\d{2}$'
ID = r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$'


class RiskEventRequest(BaseModel):
    kind: Literal['DiscontinuationNotice', 'ProductChangeNotice', 'SupplyDisruption']
    supplier: str = Field(pattern=ID)
    definition: str = Field(pattern=ID)
    revision: str = Field(min_length=1, max_length=32)
    effective_from: str = Field(pattern=DATE)
    last_time_buy: str | None = Field(default=None, pattern=DATE)
    summary: str | None = Field(default=None, max_length=600)


class AnalysisRunRequest(BaseModel):
    change_order: str | None = Field(default=None, pattern=ID)
    supplier_event: str | None = Field(default=None, pattern=ID)
    sites: list[str] = Field(default_factory=list, max_length=20)


def enabled() -> bool:
    return os.getenv('CI_ENABLED', 'true').strip().lower() not in {'0', 'false', 'no', 'off'} and (PLUGIN_ROOT / 'plugin.json').is_file()


def _module():
    if not enabled():
        raise HTTPException(404, 'Change intelligence is not enabled in this environment.')
    try:
        viewer = _viewer()
        from computer_oem_npi import change  # noqa: PLC0415 - loaded with the module
        return viewer.DS, change
    except Exception as exc:
        raise HTTPException(503, f'The change intelligence module is unavailable: {type(exc).__name__}') from exc


def _actor(identity) -> str:
    return str(identity or 'signed-in user')[:120]


@router.get('/change-orders')
def change_orders(_identity=Depends(graph_read_identity)):
    _, change = _module()
    return change.catalog()


@router.get('/change-orders/{eco_id}')
def change_order(eco_id: str, sites: list[str] = Query(default=[]), _identity=Depends(graph_read_identity)):
    ds, change = _module()
    try:
        return change.resolve_eco(ds, eco_id, sites or None)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get('/risk-events')
def risk_events(_identity=Depends(graph_read_identity)):
    ds, change = _module()
    return {'items': change.list_events(ds)}


@router.post('/risk-events', status_code=201)
def ingest_risk_event(body: RiskEventRequest, response: Response, identity=Depends(graph_read_identity)):
    ds, change = _module()
    try:
        record, created = change.ingest_event(ds, body.model_dump(), _actor(identity))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if not created:
        response.status_code = 200
    return {'event': record, 'duplicate': not created}


@router.get('/risk-events/{event_id}')
def risk_event(event_id: str, sites: list[str] = Query(default=[]), _identity=Depends(graph_read_identity)):
    ds, change = _module()
    try:
        return change.resolve_event(ds, event_id, sites or None)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post('/analysis-runs', status_code=201)
def create_run(body: AnalysisRunRequest, identity=Depends(graph_read_identity)):
    ds, change = _module()
    try:
        run = change.create_run(ds, eco_id=body.change_order, event_id=body.supplier_event, sites=body.sites or None, requested_by=_actor(identity))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {k: v for k, v in run.items() if k != 'result'}


@router.get('/analysis-runs')
def runs(limit: int = Query(default=20, ge=1, le=100), _identity=Depends(graph_read_identity)):
    _, change = _module()
    return {'items': change.list_runs(limit)}


@router.get('/analysis-runs/{run_id}')
def run(run_id: str, _identity=Depends(graph_read_identity)):
    _, change = _module()
    try:
        record = change.get_run(run_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {k: v for k, v in record.items() if k != 'result'}


@router.get('/analysis-runs/{run_id}/impact')
def run_impact(run_id: str, _identity=Depends(graph_read_identity)):
    _, change = _module()
    try:
        record = change.get_run(run_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {'run': run_id, 'result_hash': record['result_hash'], 'complete': record['complete'], 'truncated': False, **record['result']}


@router.get('/where-used')
def where_used(definition: str = Query(pattern=ID), revision: str = Query(min_length=1, max_length=32),
               as_of: str | None = Query(default=None, pattern=DATE), limit: int = Query(default=50, ge=1, le=200),
               offset: int = Query(default=0, ge=0), _identity=Depends(graph_read_identity)):
    ds, change = _module()
    from computer_oem_npi import change_analysis  # noqa: PLC0415
    data = change.load_data()
    return change_analysis.where_used(ds, data, definition, revision, as_of or data['dataset']['as_of'], limit=limit, offset=offset)


@router.get('/risk-assessments')
def risk_assessment(definition: str = Query(pattern=ID), revision: str = Query(min_length=1, max_length=32),
                    sites: list[str] = Query(default=[]), _identity=Depends(graph_read_identity)):
    ds, change = _module()
    from computer_oem_npi import change_analysis  # noqa: PLC0415
    data = change.load_data()
    return change_analysis.assess_risk(ds, data, change.list_events(ds), definition, revision, data['dataset']['as_of'], sites or None)
