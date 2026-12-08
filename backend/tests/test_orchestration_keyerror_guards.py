"""Regression guards for two KeyError risks found in the agentic orchestration review (2026-12-07)."""
import asyncio

import pytest
from fastapi import HTTPException

from backend.agentic_service import goal_routes, ontology_orchestrator
from backend.eif_platform import project_approval


def test_bridge_plan_tolerates_term_index_entries_without_iri(monkeypatch):
    monkeypatch.delenv('ONTOLOGY_AGENT_LLM_ENABLED', raising=False)
    summary = {'term_index': [{'label': 'no iri here'}, {'iri': 'urn:term:a'}]}
    result = ontology_orchestrator.plan_bridge({}, ontology_summary=summary)
    assert result['llm'] == {'enabled': False, 'mode': 'deterministic-evidence-only'}


def test_bridge_plan_tolerates_missing_term_index(monkeypatch):
    monkeypatch.delenv('ONTOLOGY_AGENT_LLM_ENABLED', raising=False)
    result = ontology_orchestrator.plan_bridge({}, ontology_summary={'term_index': None})
    assert result['status'] == 'review_required'


class _Store:
    def __init__(self, record):
        self.record = record

    def get(self, run_id):
        return self.record


def _decision(**overrides):
    record = {'context': {'plm_decision': True, 'reconciliation_id': 'rec-1'}, 'plm_check': {'ok': True}}
    record.update(overrides)
    return record


def _summary():
    return {
        'investigation': {'stage': 'D5', 'evidence_digest': 'd' * 64},
        'options': [{'option_iri': 'urn:option:1', 'finding_coverage': 'verified'}],
        'measurement_comparison': {'alternatives': [{'record_id': 'urn:option:1', 'checks': ['c'], 'feasible': True}]},
    }


@pytest.fixture
def selection(monkeypatch):
    monkeypatch.setattr(project_approval, 'review_actor', lambda *args, **kwargs: 'reviewer-a')
    monkeypatch.setattr(goal_routes, '_plm_decision_evidence', _async_return({}))
    monkeypatch.setattr(goal_routes, 'plm_publication_summary', lambda record, evidence: _summary())
    return monkeypatch


def _async_return(value):
    async def runner(*args, **kwargs):
        return value
    return runner


def _payload():
    return goal_routes.CorrectionSelection(evidence_digest='d' * 64, review_note='chosen', option_iri='urn:option:1')


@pytest.mark.parametrize('signoff', [None, {}, {'case_digest': None}])
def test_selection_without_a_signed_rca_is_refused_not_crashed(selection, signoff):
    selection.setattr(goal_routes, 'store', _Store(_decision(rca_signoff=signoff) if signoff is not None else _decision()))
    with pytest.raises(HTTPException) as refused:
        asyncio.run(goal_routes.select_correction('goal-' + 'a' * 32, _payload(), request=None))
    assert refused.value.status_code == 409
    assert 'Sign off the RCA' in refused.value.detail
