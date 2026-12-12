"""RCA for Windchill quality records: read-only evidence collection, a cited draft, a gate, and reviewer confirmation."""
import asyncio

import pytest

from backend.agentic_service import rca_agent
from backend.windchill_mcp import contract, rca_evidence

# Shapes read live on 2026-12-10 (NC-IM-0001, CAPA-IM-0001, change 00008 and the shaft process plan).
NC = {'Number': 'NC-IM-0001', 'Name': 'Motor bearing overheating', 'State': {'Value': 'EVALUATION', 'Display': 'Evaluation'},
      'Description': '<p>Industrial motor failing in the field with noise and overheating.</p>', 'NonconformanceType': {'Display': 'In Process Manufacturing'},
      'OccurrenceDate': '2026-12-08T00:00:00Z',
      'AffectedObjects': [{'Number': 'SHAFT-1500', 'Name': 'Rotor Shaft', 'LotSerialNumber': 'Lot 24-117'},
                          {'Number': 'IM-1500', 'Name': 'Induction Motor', 'LotSerialNumber': 'Lot 24-117'}]}
CAPA = {'Number': 'CAPA-IM-0001', 'Name': 'Inner race micro slip', 'State': {'Display': 'Investigation'},
        'Description': 'Loss of interference fit.', 'AffectedObjects': [{'Number': 'SHAFT-1500', 'Name': 'Rotor Shaft', 'CapaLotNumber': 'Lot 24-117'}]}
CHANGE = {'Number': '00008', 'Name': 'Bearing corrective-action package', 'State': {'Display': 'Under Review'}, 'EIF_SOURCE_ID': 'CHG-INV-031',
          'AffectedObjects': [{'Number': 'SHAFT-1500', 'Name': 'Rotor Shaft'}, {'Number': 'OP-020', 'Name': 'Finish grind bearing seat'}]}
UNRELATED = {'Number': '00010', 'Name': 'Other', 'AffectedObjects': [{'Number': 'HS-200003', 'Name': 'Sensor'}]}
PART = {'Number': 'SHAFT-1500', 'Name': 'Rotor Shaft', 'Version': 'B.2 (Design)', 'State': {'Display': 'Released'},
        'EIF_BORE_DIAMETER': 30.0, 'EIF_MATERIAL': 'Steel', 'UsedBy': [{'Number': 'ASM-ROT-1500'}]}
INVESTIGATION = {'evidence': [{'id': 'QIF-117-001', 'title': 'Shaft-seat inspection', 'lot': 'LOT-24-117', 'value': '30.032', 'result': 'Out of tolerance'},
                              {'id': 'QIF-118-001', 'title': 'Shaft-seat inspection', 'lot': 'LOT-24-118', 'value': '30.015', 'result': 'Conforming'}]}


def _reader(calls):
    async def read(tool, args):
        calls.append(args)
        assert tool == 'wc_query' and not {'method', 'body', 'confirm'} & set(args)  # read only
        es, flt = args['entity_set'], args.get('filter', '')
        if es == 'Nonconformances':
            return [NC] if 'NC-IM-0001' in flt else ([] if flt else [NC])
        if es == 'CAPAs':
            return [CAPA]
        if es == 'ChangeRequests':
            return [CHANGE, UNRELATED]
        if es == 'Parts':
            return [PART] if 'SHAFT-1500' in flt else []
        if es == 'MPMProcessPlans':
            return [{'Number': 'PP-SHF-001', 'Name': 'Shaft Machining Process Plan'}, {'Number': 'PP-HS-P100', 'Name': 'HeartSense Assembly'}]
        return []
    return read


async def _lookup(case):
    return INVESTIGATION if case == 'CHG-INV-031' else None


def _collect():
    calls = []
    return asyncio.run(rca_evidence.collect('NC', 'NC-IM-0001', _reader(calls), _lookup)), calls


def test_collects_record_related_parts_process_and_lot_evidence():
    ev, _ = _collect()
    by_source = {f['source'] for f in ev['facts']}
    assert {'NC-IM-0001', 'CAPA-IM-0001', '00008', 'SHAFT-1500', 'PP-SHF-001', 'OP-020', 'QIF-117-001', 'QIF-118-001'} <= by_source
    assert '00010' not in by_source and 'PP-HS-P100' not in by_source
    assert ev['record']['lots'] == ['24-117'] and ev['record']['parts'] == ['IM-1500', 'SHAFT-1500']
    texts = ' '.join(f['text'] for f in ev['facts'])
    assert '<p>' not in texts and 'comparison lot' in texts and 'EIF_BORE_DIAMETER 30.0' in texts
    assert [f['id'] for f in ev['facts']] == [f'E{i}' for i in range(1, len(ev['facts']) + 1)]
    assert 'Part IM-1500 could not be read in the Design view.' in ev['gaps']


def test_unknown_record_and_kind():
    with pytest.raises(LookupError):
        asyncio.run(rca_evidence.collect('NC', 'NC-NONE', _reader([]), None))
    with pytest.raises(contract.ContractError):
        rca_evidence.record_query('ECN', 'X-1')
    with pytest.raises(contract.ContractError):
        rca_evidence.record_query('NC', "x' or 1 eq 1")


def _draft(ev):
    ids = {f['source']: f['id'] for f in ev['facts']}
    return {'problem_statement': {'text': 'Field overheating on lot 24-117.', 'evidence': [ids['NC-IM-0001']]},
            'causes': [{'id': 'C1', 'category': 'method', 'statement': 'Bearing seat ground oversize at OP-020 on lot 24-117.',
                        'status': 'supported', 'why_chain': ['Fit lost', 'Seat oversize'], 'evidence_for': [ids['QIF-117-001'], ids['OP-020']],
                        'evidence_against': [], 'check': 'Measure retained shafts.'},
                       {'id': 'C2', 'category': 'measurement', 'statement': 'Final inspection did not check seat diameter.',
                        'status': 'possible', 'evidence_for': [ids['QIF-117-001']], 'check': 'Review inspection plan.'}],
            'occurrence_cause': 'C1', 'escape_point': 'C2', 'gaps': []}


def test_cited_draft_is_accepted_and_uncited_is_corrected_once():
    ev, _ = _collect()
    good = _draft(ev)
    replies = iter([{'causes': [{'id': 'C1', 'category': 'luck', 'statement': 'It just failed somehow.', 'status': 'supported'}]}, good])

    async def chat(system, prompt):
        import json
        return json.dumps(next(replies)), {'provider': 'test', 'name': 'm'}
    out = asyncio.run(rca_agent.analyze(ev, chat))
    assert out['accepted'] and out['analysis']['occurrence_cause'] == 'C1' and out['analysis_digest'] and out['confirmation'] is None


def test_gate_rejects_unknown_evidence_and_bad_links():
    ev, _ = _collect()
    known = {f['id'] for f in ev['facts']}
    bad = rca_agent.normalize({**_draft(ev), 'escape_point': 'C9'}, known)
    bad['causes'][0]['evidence_for'] = ['E999']
    problems = rca_agent.gate(bad, known)
    assert any('E999' in p for p in problems) and any('escape_point' in p for p in problems)


def test_no_model_keeps_evidence_and_no_causes():
    ev, _ = _collect()

    async def chat(system, prompt):
        raise ConnectionError('down')
    out = asyncio.run(rca_agent.analyze(ev, chat))
    assert not out['accepted'] and out['analysis'] is None and out['evidence'] and 'unavailable' in out['error']


def test_confirmation_needs_accepted_current_analysis_and_text():
    ev, _ = _collect()
    known = {f['id'] for f in ev['facts']}
    analysis = rca_agent.result(ev, rca_agent.normalize(_draft(ev), known), [], {}, None)
    record = rca_agent.confirmation_record(analysis, 'q.lead', 'Seat ground oversize at OP-020', '', 'ok', analysis['analysis_digest'])
    assert record['confirmed_by'] == 'q.lead' and record['escape_point'] is None
    with pytest.raises(LookupError):
        rca_agent.confirmation_record(analysis, 'q', 'Seat ground oversize', '', '', 'stale')
    with pytest.raises(ValueError):
        rca_agent.confirmation_record(analysis, 'q', '', '', '', None)
    with pytest.raises(ValueError):
        rca_agent.confirmation_record({**analysis, 'accepted': False}, 'q', 'Seat ground oversize', '', '', None)


def test_unreadable_record_is_unavailable_not_missing():
    import asyncio
    import pytest
    from backend.windchill_mcp import rca_evidence

    async def down(tool, args):
        raise RuntimeError('ReadTimeout')

    async def empty(tool, args):
        return []
    with pytest.raises(rca_evidence.SourceUnavailable):
        asyncio.run(rca_evidence.collect('CAPA', '0000010012', down))
    with pytest.raises(LookupError):
        asyncio.run(rca_evidence.collect('CAPA', '0000010012', empty))


def test_rejected_run_through_the_route_keeps_the_accepted_analysis(monkeypatch):
    from backend.agentic_service import change_intelligence_routes as routes, summary_agent
    from backend.windchill_mcp import poller, rca_evidence
    approved = {'record': {'kind': 'CAPA', 'number': '0000000001'}, 'accepted': True, 'analysis': {'causes': []}, 'confirmation': {'confirmed_by': 'q.lead'}}
    saved = {('CAPA', '0000000001'): approved}

    class Store:
        def get(self, kind, number): return saved.get((kind, number))
        def put(self, record): saved[(record['record']['kind'], record['record']['number'])] = record

    outcomes = [{**approved, 'accepted': False, 'analysis': None, 'confirmation': None, 'problems': ['no causes'], 'error': None, 'created_at': 't2'},
                {**approved, 'confirmation': None, 'created_at': 't3'}]

    async def reader(): return None, None
    async def collect(*_a): return {}
    async def analyze(*_a): return outcomes.pop(0)
    monkeypatch.setattr(routes, '_rca_store', Store)
    monkeypatch.setattr(routes, '_windchill_reader', reader)
    monkeypatch.setattr(rca_evidence, 'collect', collect)
    monkeypatch.setattr(poller, 'investigation_lookup', lambda _s: None)
    monkeypatch.setattr(summary_agent, 'add_lessons', lambda e: e)
    monkeypatch.setattr(rca_agent, 'analyze', analyze)
    key = ('CAPA', '0000000001')
    shown = asyncio.run(routes.run_rca(*key, _identity=None))
    assert shown['accepted'] is False                                    # the person who ran it sees the rejection
    assert saved[key]['confirmation'] == {'confirmed_by': 'q.lead'} and saved[key]['last_attempt']['problems'] == ['no causes']
    asyncio.run(routes.run_rca(*key, _identity=None))
    assert saved[key]['created_at'] == 't3' and 'last_attempt' not in saved[key]
