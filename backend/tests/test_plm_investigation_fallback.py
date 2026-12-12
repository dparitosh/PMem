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
    assert {o['option_iri']: o['finding_coverage'] for o in result['options']} == {
        'OPT-HS-A': 'requirements_not_met', 'OPT-HS-B': 'requirements_met',
        'OPT-HS-C': 'requirements_not_met', 'OPT-HS-D': 'requirements_met'}   # never 'verified': no finding was checked
    assert 'QIF-HS-118-001' in chosen['evidence']
    assert result['advisory_only'] is True


def test_without_an_investigation_the_case_still_needs_evidence(monkeypatch):
    result = _summary(monkeypatch, '99999')
    assert result['disposition'] == 'needs_evidence'
    assert result['rationale'] == 'No verification evidence was linked to this case.'
    assert result['recommendation'] is None


def test_the_recommended_option_reaches_the_windchill_json_and_pdf(monkeypatch):
    from backend.windchill_mcp import outcome_pdf, poller
    result = _summary(monkeypatch, '00009')
    assert result['recommendation'] == {'preferred_option_iris': ['OPT-HS-B'], 'basis': 'lowest_recorded_incremental_cost'}
    document = poller.outcome_document('00009', {'decision': {'result': result}}, [])
    assert document['decision']['recommendation'] == result['recommendation']
    rows = dict(row for block in outcome_pdf.blocks(document, 'x') if block[0] == 'rows' for row in block[1])
    table = next(block[2] for block in outcome_pdf.blocks(document, 'x') if block[0] == 'table' and block[1][0] == 'Option')
    assert dict(table)['OPT-HS-B'] == 'Meets every requirement; occurrence cause and escape point evidence not checked'
    assert outcome_pdf._text(rows['Recommended option']) == 'OPT-HS-B (lowest recorded incremental cost)'


def test_agent_goals_use_the_platform_model_not_the_companion_override(monkeypatch):
    from backend.agentic_service import local_llm
    monkeypatch.setenv('USE_LLM', 'ollama')
    monkeypatch.setenv('COMPANION_LLM_PROVIDER', 'anthropic')
    assert local_llm.provider_name() == 'anthropic'
    assert local_llm.provider_name(agent=True) == 'ollama'
    assert local_llm.settings(agent=True)[0] == 'ollama'
    g.model_contract()  # accepted: the agent binds to Ollama


def test_agent_call_scope_overrides_the_companion_provider(monkeypatch):
    from backend.agentic_service import local_llm
    monkeypatch.setenv('USE_LLM', 'ollama')
    monkeypatch.setenv('COMPANION_LLM_PROVIDER', 'anthropic')
    token = local_llm.AGENT_CALL.set(True)
    try:
        assert local_llm.provider_name() == 'ollama'
    finally:
        local_llm.AGENT_CALL.reset(token)
    assert local_llm.provider_name() == 'anthropic'


def test_every_ollama_call_carries_one_context_window_and_keep_alive(monkeypatch):
    import asyncio
    from backend.agentic_service import local_llm
    from backend.core import llm_runtime
    sent = []
    class Runnable:
        def __init__(self, **_): pass
        async def ainvoke(self, body): sent.append(body); return {'done': True}
    class Interface: OllamaRestRunnable = Runnable
    async def load(): return Interface
    monkeypatch.setattr(llm_runtime, 'load_ollama_interface', load)
    monkeypatch.setenv('USE_LLM', 'ollama'); monkeypatch.delenv('COMPANION_LLM_PROVIDER', raising=False)
    monkeypatch.setenv('OLLAMA_NUM_CTX', '8192'); monkeypatch.setenv('OLLAMA_KEEP_ALIVE', '30m')
    asyncio.run(local_llm._post_json(None, 'http://x', {}, {'model': 'llama3', 'options': {'num_predict': 64}}))
    assert sent[0]['options'] == {'num_ctx': 8192, 'num_predict': 64} and sent[0]['keep_alive'] == '30m'
