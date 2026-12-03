"""Golden configuration workbench API: the Computer OEM NPI module served inside EIF.

The module (backend/plugins/computer_oem_npi) keeps its own rules, solver and
governance; these routes call it in-process so the EIF web app can use it with
EIF sign-in, without the module's separate viewer server.

COEM_WORKBENCH_ENABLED=false turns the routes off for an environment.
Rule proposals and decisions still need the caller's personal project approval
key (X-Approval-Key); the module verifies it and records the verified member.
"""
from __future__ import annotations

import os
import sys
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from backend.eif_platform.authorization import graph_read_identity

PLUGIN_ROOT = Path(__file__).resolve().parents[1] / 'plugins' / 'computer_oem_npi'


class AssessmentRequest(BaseModel):
    platform: str = Field(max_length=64)
    market: str = Field(max_length=64)
    selection: list[str] = Field(max_length=64)
    evaluation_date: str = Field(default='2026-11-30', pattern=r'^\d{4}-\d{2}-\d{2}$')


class ProposalRequest(BaseModel):
    text: str = Field(min_length=5, max_length=600)


class DecisionRequest(BaseModel):
    decision: str = Field(pattern='^(approve|reject)$')
    reason: str = Field(min_length=3, max_length=400)


router = APIRouter(prefix='/api/v1/golden-config', tags=['golden-config'])


def enabled() -> bool:
    return os.getenv('COEM_WORKBENCH_ENABLED', 'true').strip().lower() not in {'0', 'false', 'no', 'off'} \
        and (PLUGIN_ROOT / 'plugin.json').is_file()


@lru_cache(maxsize=1)
def _viewer():
    if str(PLUGIN_ROOT) not in sys.path:
        sys.path.insert(0, str(PLUGIN_ROOT))
    from computer_oem_npi import viewer  # noqa: PLC0415 - optional module, loaded on first use
    return viewer


def module():
    if not enabled():
        raise HTTPException(404, 'The golden configuration workbench is not enabled in this environment.')
    try:
        return _viewer()
    except Exception as exc:  # module data or dependencies missing: say so, never guess
        raise HTTPException(503, f'The golden configuration module is unavailable: {type(exc).__name__}') from exc


@router.get('/status')
def status(_identity=Depends(graph_read_identity)):
    if not enabled():
        return {'enabled': False}
    viewer = module()
    return {'enabled': True, **viewer.health()}


@router.get('/model')
def model(_identity=Depends(graph_read_identity)):
    return module().model()


@router.post('/assessments')
def assess(body: AssessmentRequest, _identity=Depends(graph_read_identity)):
    viewer = module()
    return viewer.assess(viewer.Request(**body.model_dump()))


@router.get('/rules')
def rules(_identity=Depends(graph_read_identity)):
    return module().rule_catalog()


@router.post('/rule-proposals')
def propose(body: ProposalRequest, x_approval_key: str | None = Header(default=None), _identity=Depends(graph_read_identity)):
    viewer = module()
    return viewer.propose(viewer.Proposal(**body.model_dump()), x_approval_key)


@router.post('/rule-proposals/{proposal_id}/decisions')
def decide(proposal_id: str, body: DecisionRequest, x_approval_key: str | None = Header(default=None),
           _identity=Depends(graph_read_identity)):
    viewer = module()
    return viewer.decide(proposal_id, viewer.Decision(**body.model_dump()), x_approval_key)
