"""A correction case with no governed evidence projection uses the Engineering ODS investigation linked to its Windchill change."""
from backend.agentic_service import goal_routes as g


def _summary(monkeypatch, number):
    monkeypatch.setattr(g, '_requires_correction_gate', lambda evidence: True)
    decision = {'status': 'completed', 'plm_check': {'status': 'projection_missing', 'authority_verified': False}}
    evidence = {'decision_case': {'source_issue_id': number, 'source_change_id': 'c-1'}, 'reconciliation_id': 'r-1', 'run_id': 'run-1'}
    return g.plm_publication_summary(decision, evidence)


def test_linked_investigation_gives_a_review_required_recommendation(monkeypatch):
    result = _summary(monkeypatch, '00009')
    assert result['disposition'] == 'review_required'
    assert 'Option B' in result['summary'] and 'recorded decision' in result['summary']
    chosen = next(o for o in result['options'] if o['option_iri'] == 'OPT-HS-B')
    assert chosen['finding_coverage'] == 'verified' and 'QIF-HS-118-001' in chosen['evidence']
    assert result['advisory_only'] is True


def test_without_an_investigation_the_case_still_needs_evidence(monkeypatch):
    result = _summary(monkeypatch, '99999')
    assert result['disposition'] == 'needs_evidence'
    assert result['rationale'] == 'No verification evidence was linked to this case.'
