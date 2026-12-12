from backend.agentic_service import change_workspace as w

STATE = {'changes': {'00009': {'stage': 'awaiting_approval', 'eif_change_request': 'CR-2026-000021', 'processing_change_id': 'p1',
                               'parts': ['SHAFT-1500']},
                     '00004': {'stage': 'attached', 'attached': ['00004-v1.pdf']},
                     '00013': {'stage': 'needs_review', 'detail': 'EIF refused'}},
         'process': {'CR:00009': {'title': 'Seat tolerance', 'state': 'Open', 'owner': 'Site, Administrator',
                                  'eif_attributes': {'status': 'PENDING'}}}}


def test_inbox_rows_and_order():
    rows = w.changes(STATE)
    assert [r['number'] for r in rows] == ['00013', '00009', '00004']
    r = rows[1]
    assert r['stage'] == 'In review' and r['title'] == 'Seat tolerance' and r['eif_change_request'] == 'CR-2026-000021'
    assert r['change_control_record'] == 'p1' and r['affected_parts'] == ['SHAFT-1500'] and r['eif_status'] == 'PENDING'
    assert rows[2]['stage'] == 'Closed' and rows[0]['stage'] == 'Needs attention'


def test_one_change():
    c = w.change('00009', STATE)
    assert c['stages'] == list(w.STAGES) and c['stage_index'] == 1
    import pytest
    with pytest.raises(LookupError):
        w.change('99999', STATE)


def test_assessment_impact_and_related_quality_records():
    import asyncio

    async def read(tool, args):
        if args.get('entity_set') == 'Parts':
            flt = args['filter']
            if 'SHAFT-1500' in flt:
                return [{'Number': 'SHAFT-1500', 'UsedBy': [{'Number': 'ROTOR-1'}], 'Uses': [{'Uses': {'Number': 'KEY-1'}}]}]
            if 'ROTOR-1' in flt:
                return [{'Number': 'ROTOR-1', 'UsedBy': [{'Number': 'MOTOR-9'}]}]
            return [{'Number': 'MOTOR-9', 'UsedBy': []}]
        if args.get('entity_set') == 'CAPAs':
            return [{'Number': 'C1', 'Name': 'Shaft slip', 'State': 'Investigation',
                     'AffectedObjects': [{'Number': 'SHAFT-1500'}]},
                    {'Number': 'C2', 'Name': 'Other', 'State': 'Intake', 'AffectedObjects': [{'Number': 'X'}]}]
        raise RuntimeError('not readable')

    stored = {'accepted': True, 'confirmation': None, 'created_at': 't',
              'analysis': {'problem_statement': {'text': 'Slip'}, 'occurrence_cause': 'C2', 'escape_point': None,
                           'causes': [{'id': 'C1', 'statement': 'a'}, {'id': 'C2', 'statement': 'Fit loss'}]}}
    state = {**STATE, 'process': {**STATE['process'], 'CAPA:C1': {'detail': 'Draft ready', 'eif_attached': ['EIF-RCA-C1.pdf']}}}
    r = asyncio.run(w.assessment('00009', read, lambda k, n: stored if n == 'C1' else None, state))
    assert r['impact'] == [{'part': 'SHAFT-1500', 'used_in': [['ROTOR-1', 'MOTOR-9']], 'children': ['KEY-1']}]
    assert r['top_assemblies'] == ['MOTOR-9']
    assert [x['number'] for x in r['related']] == ['C1']
    c1 = r['related'][0]
    assert c1['shared_parts'] == ['SHAFT-1500'] and c1['reports'] == ['EIF-RCA-C1.pdf']
    assert c1['analysis']['occurrence_cause'] == 'Fit loss' and c1['analysis']['problem'] == 'Slip'
    assert len(r['gaps']) == 2


def test_assessment_reports_windchill_unavailable():
    import asyncio
    import pytest
    from backend.windchill_mcp import rca_evidence

    async def down(tool, args):
        raise RuntimeError('ReadTimeout')
    with pytest.raises(rca_evidence.SourceUnavailable):
        asyncio.run(w.assessment('00009', down, None, STATE))


def test_windchill_change_links_to_its_ods_investigation():
    inv = w.investigation_for('00009')
    assert inv and inv['change'] == 'CHG-INV-045'
    assert inv['engine_choice'] == 'OPT-HS-B' and inv['recorded_decision']['option'] == 'OPT-HS-B'
    passing = {o['id'] for o in inv['options'] if o['passes']}
    assert passing == {'OPT-HS-B', 'OPT-HS-D'}
    assert inv['findings']['escape_point'] == ['INSP-PLAN-HS-020']
    assert w.investigation_for('99999') is None


def test_scenarios_do_not_mix_inspections():
    from backend.agentic_service import change_investigation as ci
    b02 = {c: next(r for r in ci.resolve(c)['rules']['rules'] if r['rule'] == 'B02') for c in ('CHG-INV-031', 'CHG-INV-045')}
    assert all('QIF-HS' not in e for e in b02['CHG-INV-031']['evidence'])
    assert all(e.startswith('QIF-HS') for e in b02['CHG-INV-045']['evidence'])


def test_a_change_gives_the_linked_records_of_its_result(tmp_path, monkeypatch):
    import json
    from backend.agentic_service import change_workspace
    monkeypatch.setenv('WINDCHILL_OUTBOX_DIR', str(tmp_path))
    found = {'capas': [{'number': 'C17'}], 'history': []}
    (tmp_path / 'new.json').write_text(json.dumps({'decision': {}, 'linked_quality': found}), encoding='utf-8')
    (tmp_path / 'old.json').write_text(json.dumps({'decision': {}}), encoding='utf-8')
    state = {'changes': {'1': {'stage': 'attached', 'outcome_file': 'new.json'}, '2': {'stage': 'attached', 'outcome_file': 'old.json'}}}
    assert change_workspace.change('1', state)['linked_quality'] == found
    assert change_workspace.change('2', state)['linked_quality'] is None
