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
