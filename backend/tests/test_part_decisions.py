"""The Companion answers decision questions about a part from EIF's Windchill decision records, like the PDF."""
import json

from backend.agentic_service import part_decisions as p


def _record(tmp_path, name, number, done, disposition='needs_evidence', parts=('SHAFT-1', 'ASM-1'), approvals=None, owner=None):
    change = {'title': 'Micro slip', 'state': 'Open', 'parts': [{'number': x, 'name': ''} for x in parts]}
    if owner:
        change['owner'] = owner
    doc = {'contract': 'eif-windchill-outcome-v1', 'windchill': {'change_number': number}, 'eif': {'completed_at': done},
           'decision': {'disposition': disposition, 'summary': 'Hold permanent correction.', 'rationale': 'No test linked.',
                        'recommendation': 'From CAPA 7: O1 Rework', 'next_action': 'Link the test.'},
           'linked_quality': {'change': change}, 'approvals': approvals or [{'by': 'svc', 'automatic': True}]}
    (tmp_path / name).write_text(json.dumps(doc), encoding='utf-8')


def test_a_decision_question_on_a_part_is_answered_from_the_latest_records(tmp_path, monkeypatch):
    _record(tmp_path, '10-a.json', '10', '2026-12-14T00:00:00Z', disposition='review_required')
    _record(tmp_path, '10-a-r2.json', '10', '2026-12-15T00:00:00Z', owner='j.smith')      # the latest for change 10
    _record(tmp_path, '11-a.json', '11', '2026-12-13T00:00:00Z', parts=('HOUS-1',))
    monkeypatch.setenv('WINDCHILL_OUTBOX_DIR', str(tmp_path))
    state = {'process': {}}
    result = p.answer('Which decisions were made to fix shaft-1?', state, lambda parts: [])
    assert result['generation']['status'] == 'not_requested' and result['answerable']
    text = result['response']
    assert text.startswith('1 Windchill change on SHAFT-1 has an EIF decision record: 1 on hold for missing evidence')
    assert 'Change 10 - Micro slip' in text and 'Recommendation: From CAPA 7: O1 Rework' in text and 'Change 11' not in text
    assert 'Assigned reviewer: j.smith (Windchill owner); review pending.' in text and 'No approved lesson exists for SHAFT-1 yet.' in text


def test_other_questions_and_unknown_parts_are_left_to_the_graph(tmp_path, monkeypatch):
    _record(tmp_path, '10-a.json', '10', '2026-12-15T00:00:00Z')
    monkeypatch.setenv('WINDCHILL_OUTBOX_DIR', str(tmp_path))
    assert p.answer('What material is SHAFT-1?', {}) is None
    assert p.answer('Why does SHAFT-10 slip?', {}) is None                   # not a part on a record
    assert p.answer('Why does SHAFT-1 slip?', {}, None) is not None


def test_a_person_review_is_named_and_the_owner_comes_from_the_poller_state(tmp_path, monkeypatch):
    _record(tmp_path, '10-a.json', '10', '2026-12-15T00:00:00Z', approvals=[{'by': 'q.lead', 'automatic': False}])
    _record(tmp_path, '12-a.json', '12', '2026-12-14T00:00:00Z')
    monkeypatch.setenv('WINDCHILL_OUTBOX_DIR', str(tmp_path))
    text = p.answer('root cause of SHAFT-1', {'process': {'CR:12': {'owner': 'a.owner'}}})['response']
    assert 'Reviewed in EIF by q.lead.' in text and 'Assigned reviewer: a.owner (Windchill owner)' in text
