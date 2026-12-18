"""Ontology-driven analytics history: profiles declare tracked properties; versions and value changes per entity."""
import json
from datetime import datetime, timezone

import pytest

from backend.data_pipeline_service import analytics_history as ah
from backend.data_pipeline_service.analytics_profiles import validate_profile
from backend.graph_service import windchill_snapshot as wc

W = wc.NS
T = lambda day, hour=0: datetime(2026, 12, day, hour, tzinfo=timezone.utc)


def rows(*items):
    return [{'observation_key': k, 'property_iri': p, 'value': v, 'observed_at': at} for k, p, v, at in items]


def test_versions_and_value_changes_follow_time_order_not_arrival_order():
    late = ('e2', W + 'status', 'UNDER_REVIEW', T(12))                 # arrived last, happened in between
    versions, changes = ah.rebuild(rows(('e1', W + 'status', 'OPEN', T(10)), ('e3', W + 'status', 'RESOLVED', T(14)), late,
                                        ('e3', W + 'name', 'Seat rework', T(14))))
    assert [c['to_value'] for c in changes if c['property_iri'] == W + 'status'] == ['OPEN', 'UNDER_REVIEW', 'RESOLVED']
    assert [(v['valid_from'], v['valid_to']) for v in versions] == [(T(10), T(12)), (T(12), T(14)), (T(14), None)]
    assert versions[-1]['property_values'] == {W + 'status': 'RESOLVED', W + 'name': 'Seat rework'}


def test_a_repeated_value_is_not_a_change_and_values_carry_forward():
    versions, changes = ah.rebuild(rows(('a', W + 'status', 'Plan', T(1)), ('a', W + 'owner', 'Ana', T(1)),
                                        ('b', W + 'status', 'Plan', T(2)), ('c', W + 'owner', 'Raj', T(3))))
    assert len(versions) == 2 and versions[1]['property_values'] == {W + 'status': 'Plan', W + 'owner': 'Raj'}
    assert [(c['property_iri'], c['from_value'], c['to_value']) for c in changes] == [
        (W + 'owner', None, 'Ana'), (W + 'status', None, 'Plan'), (W + 'owner', 'Ana', 'Raj')]


class Cursor:
    def __init__(self):
        self.observations, self.sql = {}, []

    def execute(self, sql, args=()):
        self.sql.append(sql.split()[0] + ' ' + sql.split()[2])
        self.last = None
        if sql.startswith('INSERT INTO eif_history_observation'):
            key = (args[0], args[3])
            self.last = None if key in self.observations else (1,)
            self.observations.setdefault(key, dict(zip(('observation_key', 'class_iri', 'entity_iri', 'property_iri', 'value', 'observed_at'), args)))
        elif sql.startswith('SELECT observation_key'):
            self.rows = [(o['observation_key'], o['property_iri'], o['value'], o['observed_at'])
                         for o in self.observations.values() if (o['class_iri'], o['entity_iri']) == args]

    def fetchone(self):
        return self.last

    def fetchall(self):
        return self.rows


def test_only_tracked_class_properties_are_stored_and_repeats_are_ignored():
    obs = [{'observation_key': 'event:1', 'class_iri': W + 'Change', 'entity_iri': W + 'change:10027', 'observed_at': T(1),
            'values': {W + 'status': 'OPEN', W + 'name': 'Outer race', W + 'owner': ''}}]
    cursor = Cursor()
    assert ah.store(obs, {(W + 'Change', W + 'status')}, 'windchill', cursor) == 1
    assert list(cursor.observations) == [('event:1', W + 'status')]
    assert ah.store(obs, {(W + 'Change', W + 'status')}, 'windchill', cursor) == 0      # same event again: nothing rebuilt


def test_the_windchill_profile_declares_its_history_from_its_own_dimensions(tmp_path):
    track = ah.tracked()
    assert track['windchill'] == {(W + 'Change', W + 'status'), (W + 'CAPA', W + 'status'), (W + 'CAPA', W + 'owner')}
    bad = {'profile': {**json.loads((ah.profiles_dir() / 'windchill-changes-quality.json').read_text(encoding='utf-8'))['profile'],
                       'history': {'source': 'unknown', 'track': [{'role': 'change', 'property_iri': W + 'status'}]}}}
    (tmp_path / 'bad.json').write_text(json.dumps(bad))
    with pytest.raises(ValueError, match='no history source'):
        ah.tracked(tmp_path)


@pytest.mark.parametrize('history, message', [
    ({'source': 'windchill', 'track': [{'role': 'missing', 'property_iri': W + 'status'}]}, 'declared dimension role'),
    ({'source': 'windchill', 'track': []}, '1-24'),
    ({'source': 'Windchill!', 'track': [{'role': 'change', 'property_iri': W + 'status'}]}, 'source name'),
])
def test_invalid_history_sections_are_rejected(history, message):
    profile = json.loads((ah.profiles_dir() / 'windchill-changes-quality.json').read_text(encoding='utf-8'))['profile']
    with pytest.raises(ValueError, match=message):
        validate_profile({**profile, 'history': history})


def test_windchill_adapter_uses_the_snapshot_iris_and_the_checkpoint():
    loaded = [({'event_id': 'n', 'captured_at': '2026-12-16T00:00:00Z', 'occurred_at': '2026-12-15T09:00:00Z'},
               {'change_number': '10027', 'state': 'OPEN', 'name': 'Outer race'}),
              ({'event_id': 'o', 'captured_at': '2026-12-10T00:00:00Z'}, {'change_number': '10027', 'state': 'NEW'})]
    state = {'process': {'CAPA:1': {'kind': 'CAPA', 'number': '1', 'state': 'Plan', 'owner': 'Ana', 'modified': 'h1',
                                    'checked_at': '2026-12-11T00:00:00Z'}}}
    out = wc.history_observations('2026-12-12T00:00:00Z', loader=lambda: (loaded, state))
    change, capa = out
    assert change['entity_iri'] == wc.entity_iri('Change', '10027') and change['observed_at'] == T(15, 9)   # when it happened
    assert change['values'][W + 'status'] == 'OPEN' and capa['observation_key'] == 'capa:1:h1'
    assert len(out) == 2                                                                             # older event: before checkpoint


def test_off_by_default(monkeypatch):
    monkeypatch.delenv('ANALYTICS_HISTORY_ENABLED', raising=False)
    assert ah.enabled() is False and ah.scan_once() is None
