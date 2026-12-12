"""KPI answers copy recorded figures and refuse questions the reports do not cover."""
import asyncio

import httpx

from backend.agentic_service import kpi_assistant as assistant
from backend.data_pipeline_service import mart_report


def kpi(name, value, unit='count', population=10, history=None, records=None, record='Change request'):
    return {'name': name, 'value': value, 'unit': unit, 'population': population, 'record': record, 'snapshots': [],
            'history': history and {'by': 'Opened', 'limited': False, 'points': [{'day': day, 'value': v} for day, v in history]},
            **({'records': records} if records else {})}


REPORT = {'mart_id': 'a' * 64, 'model_name': 'Approvals', 'model_version': '1.0.0', 'created_at': '2026-12-13T01:00:00+05:30',
          'matches': {'10019': True, '10023': False},
          'kpis': [kpi('Changes awaiting review', 6, population=52, history=[('2026-12-09', 2), ('2026-12-10', 4)]),
                   kpi('Average hours to authorization', 3.0493, 'h', 42, [('2026-12-10', 8.4), ('2026-12-11', 0.0004)]),
                   kpi('Checks not met', 1, population=2, records=['Escape point'], record='Decision check')],
          'breakdowns': [{'record': 'Decision', 'name': 'Outcome', 'limited': False, 'groups': [{'name': 'authorized', 'count': 4}, {'name': 'accepted', 'count': 4}]},
                         {'record': 'Decision', 'name': 'Decisions by reviewer', 'limited': False, 'linked': True, 'groups': [{'name': 'A', 'count': 5}, {'name': 'B', 'count': 3}]}]}
MART = {'mart_id': 'a' * 64, 'model_name': 'Approvals', 'model_status': 'approved', 'created_at': '2026-12-13T01:00:00+05:30'}


def ask(question, choose=None, marts=(MART,)):
    seen = []

    async def read(tool, inputs):
        seen.append((tool, inputs))
        return {'marts': list(marts)} if tool == 'analytics.marts' else REPORT

    async def first(_, options):
        return list(options)[:1]

    return asyncio.run(assistant.answer(question, read, choose or first)), seen


def test_answer_copies_recorded_figures_and_source():
    result, seen = ask('How many changes are awaiting review?')
    assert result['lines'] == ['Changes awaiting review: 6 of 52.']
    assert result['metrics'][0]['source']['mart_id'] == 'a' * 64
    assert result['advisory_only'] is True
    assert [tool for tool, _ in seen] == ['analytics.marts', 'analytics.mart.report']


def test_trend_question_adds_daily_history():
    result, _ = ask('What is the trend of the average time to approve?')
    assert 'highest 8.4 h on 2026-12-10, lowest under 0.01 h on 2026-12-11' in result['lines'][0]


def test_unrelated_question_never_reaches_the_model():
    async def forbidden(*_):
        raise AssertionError('no metric shares the subject')
    result, _ = ask('What is the scrap cost of the bearing line?', forbidden)
    assert result['answerable'] is False and result['metrics'] == []


def test_record_number_outside_the_reports_is_refused():
    result, _ = ask('Which checks are not met for change 10023?')
    assert result['answerable'] is False and '10023 is not in the reporting data.' in result['notes']
    known, _ = ask('Which checks are not met for change 10019?')
    assert known['lines'] == ['Checks not met: 1 of 2 (Escape point).']


def test_who_question_uses_the_breakdown_that_names_people():
    assert ask('Who approves the changes?')[0]['lines'] == ['Decisions by reviewer: A 5; B 3.']


def test_model_failure_falls_back_to_words_and_says_so():
    async def down(*_):
        raise httpx.ConnectError('offline')
    result, _ = ask('How many changes are awaiting review?', down)
    assert result['selected_by'] == 'words' and result['lines'][0].startswith('Changes awaiting review: 6')
    assert any('language model was unavailable' in note for note in result['notes'])


def test_drafts_and_older_snapshots_are_not_reported():
    older = {**MART, 'mart_id': 'b' * 64, 'created_at': '2026-12-01T00:00:00+05:30'}
    draft = {**MART, 'mart_id': 'c' * 64, 'model_name': 'Draft', 'model_status': 'draft'}
    assert assistant.latest_approved([older, draft, MART]) == [MART]
    assert ask('How many changes?', marts=(draft,))[0]['answerable'] is False


def test_dates_are_not_record_numbers():
    assert assistant.identifiers('Compare 2026 and 2026-12-10 for CR-2026-000045 and 10019') == ['CR-2026-000045', '10019']


def test_report_labels_and_numbers():
    assert mart_report.label('urn:x:activity:hours_to_authorization') == 'Hours to authorization'
    assert mart_report.label('https://x.example/ns#hasStatus') == 'Has status'
    assert mart_report.number('6') == 6 and mart_report.number('3.04931') == 3.0493 and mart_report.number(None) is None
