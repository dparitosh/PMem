"""Ontology-driven history for analytics: versions (type 2 slowly changing dimension) and value changes
(transaction fact) for the dimension properties an analytics profile tracks.

An analytics profile in config/analytics-profiles declares, under "history", its source and the dimension
properties to keep history for (role -> the dimension's ontology class, property_iri -> an ontology property).
Nothing here names a record type or field: classes and properties come from the profiles.

Loaded incrementally (ANALYTICS_HISTORY_ENABLED, every ANALYTICS_HISTORY_MINUTES) inside the data-pipeline
supervisor. Each source adapter returns observations newer than its checkpoint; each value is stored once
(observation key + property), then every touched entity's versions and value changes are rebuilt from all its
observations in time order, so repeated and late events land correctly.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from psycopg.types.json import Jsonb

SCHEDULE = 'schedule'


def _windchill(after):
    from backend.graph_service.windchill_snapshot import history_observations
    return history_observations(after)


# source name in a profile's history section -> adapter(after_checkpoint) -> observations
SOURCES: dict[str, Callable[[str], list[dict]]] = {'windchill': _windchill}


def enabled() -> bool:
    return os.getenv('ANALYTICS_HISTORY_ENABLED', 'false').strip().lower() == 'true'


def interval_minutes() -> int:
    try:
        return max(1, min(1440, int(os.getenv('ANALYTICS_HISTORY_MINUTES', '15'))))
    except ValueError:
        return 15


def profiles_dir() -> Path:
    root = Path(__file__).resolve().parents[2]
    return Path(os.getenv('ANALYTICS_PROFILES_DIR', '') or root / 'config' / 'analytics-profiles')


def tracked(directory: Path | None = None) -> dict[str, set[tuple[str, str]]]:
    """source -> {(class_iri, property_iri)} declared by the profiles' history sections."""
    from .analytics_profiles import validate_profile
    out: dict[str, set[tuple[str, str]]] = {}
    for path in sorted((directory or profiles_dir()).glob('*.json')):
        profile = json.loads(path.read_text(encoding='utf-8')).get('profile') or {}
        if 'history' not in profile:
            continue
        validate_profile(profile)
        classes = {d['role']: d['class_iri'] for d in profile['dimensions']}
        source = profile['history']['source']
        if source not in SOURCES:
            raise ValueError(f'{path.name}: no history source named {source!r} (known: {", ".join(sorted(SOURCES))})')
        out.setdefault(source, set()).update((classes[t['role']], t['property_iri']) for t in profile['history']['track'])
    return out


def _time(value):
    try:
        found = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    return found if found.tzinfo else found.replace(tzinfo=timezone.utc)


def rebuild(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Versions and value changes of one entity from its observations (observation_key, property_iri, value, observed_at)."""
    events: dict[tuple, dict] = {}
    for row in rows:
        events.setdefault((row['observed_at'], row['observation_key']), {})[row['property_iri']] = row['value']
    current: dict[str, str] = {}
    versions, changes = [], []
    for (at, key), values in sorted(events.items()):
        for prop, value in sorted(values.items()):
            if current.get(prop) != value:
                changes.append({'property_iri': prop, 'changed_at': at, 'from_value': current.get(prop), 'to_value': value,
                                'observation_key': key})
        merged = {**current, **values}
        if merged != current or not versions:
            if versions:
                versions[-1]['valid_to'] = at
            versions.append({'version_no': len(versions) + 1, 'valid_from': at, 'valid_to': None, 'property_values': merged})
        current = merged
    return versions, changes


def store(observations: list[dict], wanted: set[tuple[str, str]], source: str, cursor) -> int:
    """Insert the tracked values of new observations; rebuild every entity they touch. Returns entities rebuilt."""
    touched = set()
    for o in observations:
        for prop, value in (o.get('values') or {}).items():
            if (o['class_iri'], prop) not in wanted or value in (None, ''):
                continue
            cursor.execute('INSERT INTO eif_history_observation(observation_key,class_iri,entity_iri,property_iri,value,observed_at,source) '
                           'VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING 1',
                           (o['observation_key'], o['class_iri'], o['entity_iri'], prop, str(value), o['observed_at'], source))
            if cursor.fetchone():
                touched.add((o['class_iri'], o['entity_iri']))
    for class_iri, entity in sorted(touched):
        cursor.execute('SELECT observation_key,property_iri,value,observed_at FROM eif_history_observation WHERE class_iri=%s AND entity_iri=%s',
                       (class_iri, entity))
        rows = [dict(zip(('observation_key', 'property_iri', 'value', 'observed_at'), r)) for r in cursor.fetchall()]
        versions, changes = rebuild(rows)
        cursor.execute('DELETE FROM eif_history_version WHERE class_iri=%s AND entity_iri=%s', (class_iri, entity))
        cursor.execute('DELETE FROM eif_history_value_change WHERE class_iri=%s AND entity_iri=%s', (class_iri, entity))
        for v in versions:
            cursor.execute('INSERT INTO eif_history_version(class_iri,entity_iri,version_no,valid_from,valid_to,property_values) '
                           'VALUES(%s,%s,%s,%s,%s,%s)', (class_iri, entity, v['version_no'], v['valid_from'], v['valid_to'], Jsonb(v['property_values'])))
        for c in changes:
            cursor.execute('INSERT INTO eif_history_value_change(class_iri,entity_iri,property_iri,changed_at,from_value,to_value,observation_key) '
                           'VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',
                           (class_iri, entity, c['property_iri'], c['changed_at'], c['from_value'], c['to_value'], c['observation_key']))
    return len(touched)


def _connect():
    from backend.mesh_store import PostgresRegistry
    return PostgresRegistry('analytics_history')._connect()


def load(now: datetime | None = None, *, sources=None, track=None) -> dict:
    """One incremental load of every source the profiles track. Safe to repeat."""
    now = now or datetime.now(timezone.utc)
    sources, track = sources or SOURCES, track if track is not None else tracked()
    result = {}
    with _connect() as db, db.transaction(), db.cursor() as cursor:
        cursor.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', ('analytics-history',))
        for source, wanted in sorted(track.items()):
            cursor.execute('SELECT position FROM eif_history_checkpoint WHERE source=%s', (source,))
            row = cursor.fetchone()
            after = row[0] if row else ''
            observations = sources[source](after)
            rebuilt = store(observations, wanted, source, cursor)
            position = max([after] + [str(o.get('received') or '') for o in observations])
            cursor.execute('INSERT INTO eif_history_checkpoint(source,position,loaded_at) VALUES(%s,%s,now()) '
                           'ON CONFLICT(source) DO UPDATE SET position=EXCLUDED.position,loaded_at=now()', (source, position))
            result[source] = {'observations': len(observations), 'entities_rebuilt': rebuilt, 'checkpoint': position}
        cursor.execute('INSERT INTO eif_history_checkpoint(source,position,loaded_at) VALUES(%s,%s,now()) '
                       'ON CONFLICT(source) DO UPDATE SET position=EXCLUDED.position,loaded_at=now()', (SCHEDULE, now.isoformat()))
    return result


def scan_once(now: datetime | None = None) -> dict | None:
    if not enabled():
        return None
    now = now or datetime.now(timezone.utc)
    with _connect() as db, db.cursor() as cursor:
        cursor.execute('SELECT position FROM eif_history_checkpoint WHERE source=%s', (SCHEDULE,))
        row = cursor.fetchone()
    last = _time(row[0]) if row else None
    if last and (now - last).total_seconds() < interval_minutes() * 60:
        return None
    return load(now)


# ---- reports (any tracked class and property) ----------------------------------------------------------------

def as_of(class_iri: str, property_iri: str, at: datetime) -> list[dict]:
    """Entities per value at a moment, for example the backlog per state on a past date."""
    with _connect() as db, db.cursor() as c:
        c.execute('SELECT property_values->>%s AS value,count(*) FROM eif_history_version WHERE class_iri=%s AND valid_from<=%s '
                  'AND (valid_to IS NULL OR valid_to>%s) AND property_values ? %s GROUP BY 1 ORDER BY 2 DESC,1',
                  (property_iri, class_iri, at, at, property_iri))
        return [{'value': v, 'entities': n} for v, n in c.fetchall()]


def time_in_value(class_iri: str, property_iri: str, now: datetime | None = None) -> list[dict]:
    """Hours entities kept each value: finished stays, and current stays so far."""
    now = now or datetime.now(timezone.utc)
    with _connect() as db, db.cursor() as c:
        c.execute('''SELECT to_value,
                       count(*) FILTER (WHERE left_at IS NOT NULL),
                       avg(extract(epoch FROM left_at-changed_at)/3600) FILTER (WHERE left_at IS NOT NULL),
                       max(extract(epoch FROM left_at-changed_at)/3600) FILTER (WHERE left_at IS NOT NULL),
                       count(*) FILTER (WHERE left_at IS NULL),
                       avg(extract(epoch FROM %s-changed_at)/3600) FILTER (WHERE left_at IS NULL)
                     FROM (SELECT to_value,changed_at,lead(changed_at) OVER (PARTITION BY entity_iri ORDER BY changed_at) AS left_at
                           FROM eif_history_value_change WHERE class_iri=%s AND property_iri=%s) s
                     GROUP BY to_value ORDER BY to_value''', (now, class_iri, property_iri))
        number = lambda v: None if v is None else round(float(v), 2)
        return [{'value': v, 'finished_stays': done, 'average_hours': number(avg), 'longest_hours': number(longest),
                 'entities_now': open_, 'average_hours_so_far': number(so_far)} for v, done, avg, longest, open_, so_far in c.fetchall()]


def entity_history(entity_iri: str) -> dict:
    with _connect() as db, db.cursor() as c:
        c.execute('SELECT class_iri,version_no,valid_from,valid_to,property_values FROM eif_history_version WHERE entity_iri=%s '
                  'ORDER BY class_iri,version_no', (entity_iri,))
        versions = [dict(zip(('class_iri', 'version', 'valid_from', 'valid_to', 'values'), r)) for r in c.fetchall()]
        c.execute('SELECT property_iri,changed_at,from_value,to_value FROM eif_history_value_change WHERE entity_iri=%s '
                  'ORDER BY changed_at,property_iri', (entity_iri,))
        changes = [dict(zip(('property_iri', 'changed_at', 'from_value', 'to_value'), r)) for r in c.fetchall()]
    return {'entity_iri': entity_iri, 'versions': versions, 'value_changes': changes}


def last_load() -> dict:
    with _connect() as db, db.cursor() as c:
        c.execute('SELECT source,position,loaded_at FROM eif_history_checkpoint ORDER BY source')
        return {s: {'position': p, 'loaded_at': at} for s, p, at in c.fetchall()}
