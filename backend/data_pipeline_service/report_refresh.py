"""Scheduled refresh of reporting tables under a reporting model a person approved once.

Configured in config/report-refresh.json (REPORT_REFRESH_CONFIG); runs when EIF_REPORT_REFRESH_ENABLED is true,
inside the data-pipeline job supervisor. Each refresh reuses the existing, approved workflows, one step per scan:

1. graph-source-snapshot: a new time-stamped snapshot of the source (for example Windchill or EIF approvals).
2. rdf-semantic-materialize: prepare its records as a new dataset.
3. The reporting model approved for an earlier dataset is carried to the new dataset, but only when its name,
   version and definition are identical; a changed definition still needs a person's approval.
4. semantic-business-mart: fill the reporting tables, which appear in KPIs and trends.

Every step is an ordinary governed run with its own run record; the carried approval names the original approver.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ACTOR = 'report-refresh'
STAMPED_SOURCES = {'windchill:': 'windchill-until-', 'activity:': 'activity-until-'}
STEPS = {'snapshot': 'graph-source-snapshot', 'prepare': 'rdf-semantic-materialize', 'report': 'semantic-business-mart'}
FAILED = {'failed', 'cancelled', 'dead_letter', 'timed_out'}


def enabled() -> bool:
    return os.getenv('EIF_REPORT_REFRESH_ENABLED', 'false').strip().lower() == 'true'


def load_config(path: str | None = None) -> list[dict]:
    root = Path(__file__).resolve().parents[2]
    path = Path(path or os.getenv('REPORT_REFRESH_CONFIG', '') or root / 'config' / 'report-refresh.json')
    if not path.is_absolute():
        path = root / path
    entries = json.loads(path.read_text(encoding='utf-8')).get('refreshes') or []
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get('name') or entry.get('source') not in STAMPED_SOURCES or not entry.get('model_name'):
            raise ValueError(f'{path}: each refresh needs name, model_name and source ({", ".join(STAMPED_SOURCES)})')
        hours = entry.get('interval_hours', 24)
        if not isinstance(hours, (int, float)) or not 1 <= hours <= 24 * 31:
            raise ValueError(f'{path}: interval_hours must be between 1 and 744')
    return entries


def _store():
    from backend.mesh_store import PostgresRegistry
    return PostgresRegistry('report_refreshes')


def _definition(job_type: str) -> dict | None:
    from . import job_definitions
    found = [d for d in job_definitions.all_definitions()
             if d.get('job_type') == job_type and d.get('lifecycle_state') == 'approved' and d.get('enabled')]
    return max(found, key=lambda d: tuple(int(x) for x in str(d['version']).split('.')), default=None)


def _result(run: dict) -> dict:
    from backend.artifact_store import ArtifactStore
    _, path = ArtifactStore().resolve((run.get('output_manifest') or {})['result_artifact_id'])
    return json.loads(Path(path).read_bytes())


def approved_model(name: str) -> dict | None:
    """The newest approved reporting model with this name (any dataset)."""
    from backend.mesh_store import PostgresRegistry
    with PostgresRegistry('analytics_models')._connect() as db, db.cursor() as c:
        c.execute("SELECT model_id,dataset_id,name,version,definition,approved_by FROM eif_analytics_models "
                  "WHERE name=%s AND status='approved' ORDER BY approved_at DESC NULLS LAST,created_at DESC LIMIT 1", (name,))
        row = c.fetchone()
    return dict(zip(('model_id', 'dataset_id', 'name', 'version', 'definition', 'approved_by'), row)) if row else None


def carry_model(base: dict, dataset_id: str) -> str:
    """The same model on the new dataset; approved because the approved definition is unchanged."""
    from backend.mesh_store import PostgresRegistry
    from .analytics_models import create_model
    model_id = create_model(dataset_id, base['name'], base['version'], base['definition'], ACTOR)
    canonical = {'dataset_id': dataset_id, 'name': base['name'], 'version': base['version'], 'definition': base['definition']}
    if hashlib.sha256(json.dumps(canonical, sort_keys=True, separators=(',', ':')).encode()).hexdigest() != model_id:
        raise ValueError('Carried reporting model does not match the approved definition')
    approver = f"{base['approved_by']} (refresh of model {base['model_id'][:12]})"[:200]
    with PostgresRegistry('analytics_models')._connect() as db, db.transaction(), db.cursor() as c:
        c.execute("UPDATE eif_analytics_models SET status='approved',approved_by=%s,approved_at=now() "
                  "WHERE model_id=%s AND status='draft'", (approver, model_id))
    return model_id


def _start(step: str, payload: dict, entry: dict, enqueue) -> dict:
    definition = _definition(STEPS[step])
    if not definition:
        return {'stage': 'blocked', 'detail': f'No approved, enabled {STEPS[step]} workflow; the installer approves it once'}
    run = enqueue(definition, {**payload, 'execution_actor': ACTOR}, correlation_id=f"report-refresh:{entry['name']}:{step}")
    return {'stage': step, 'run_id': run['run_id']}


def advance(entry: dict, state: dict, *, now: datetime, get_run, enqueue, result=_result, model=approved_model,
            carry=carry_model) -> dict:
    """One step of one refresh. Returns the new state."""
    stage = state.get('stage') or 'idle'
    if stage in STEPS:
        run = get_run(state['run_id']) or {}
        status = run.get('status')
        if status in FAILED:
            return {**state, 'stage': 'failed', 'detail': f'{STEPS[stage]} run {state["run_id"]} {status}', 'finished_at': now.isoformat()}
        if status != 'completed':
            return state
        output = result(run)
        if stage == 'snapshot':
            source = output.get('source') or {}
            return {**state, **_start('prepare', {'source_id': output['source_id'], 'artifact_id': source['artifact_id']}, entry, enqueue)}
        if stage == 'prepare':
            dataset = output.get('dataset_id') or (output.get('semantic_dataset') or {}).get('dataset_id')
            base = model(entry['model_name'])
            if not base:
                return {**state, 'stage': 'blocked', 'dataset_id': dataset,
                        'detail': f"Approve a reporting model named {entry['model_name']!r} once (Data Products > Prepare data)"}
            model_id = carry(base, dataset)
            return {**state, 'dataset_id': dataset, 'model_id': model_id,
                    **_start('report', {'dataset_id': dataset, 'analytics_model_id': model_id, 'algorithm': 'business-mart'}, entry, enqueue)}
        return {'stage': 'idle', 'started_at': state.get('started_at'), 'last_completed_at': now.isoformat(), 'mart_id': (output.get('mart') or {}).get('mart_id'),
                'dataset_id': state.get('dataset_id'), 'model_id': state.get('model_id')}
    last = state.get('started_at')
    due = not last or now - datetime.fromisoformat(last) >= timedelta(hours=float(entry.get('interval_hours', 24)))
    if not due:
        return state
    stamp = now.strftime('%Y%m%dT%H%M%SZ')
    payload = {'algorithm': 'graph-snapshot', 'name': f"{entry['name']} {stamp}", 'ontology_id': entry['source'] + stamp,
               'graph_publication_id': STAMPED_SOURCES[entry['source']] + stamp, 'namespace': ''}
    return {'started_at': now.isoformat(), 'last_completed_at': state.get('last_completed_at'), **_start('snapshot', payload, entry, enqueue)}


def scan_once(now: datetime | None = None) -> list[str]:
    """Advance every configured refresh by at most one step."""
    if not enabled():
        return []
    from . import run_records
    store, now, out = _store(), now or datetime.now(timezone.utc), []
    for entry in load_config():
        state = store.get(entry['name']) or {}
        try:
            new = advance(entry, state, now=now, get_run=run_records.get, enqueue=run_records.enqueue)
        except Exception as exc:  # noqa: BLE001 - one refresh must not stop the others
            new = {**state, 'stage': 'failed', 'detail': str(exc)[:500], 'finished_at': now.isoformat()}
        if new.get('stage') in {'failed', 'blocked'} and state.get('stage') == new.get('stage'):
            new = state if new.get('detail') == state.get('detail') else new
        if new != state:
            store.put(entry['name'], new)
        out.append(f"{entry['name']}: {new.get('stage')}")
    return out


def status() -> list[dict]:
    store = _store()
    return [{'name': entry['name'], 'source': entry['source'], 'model_name': entry['model_name'],
             'interval_hours': entry.get('interval_hours', 24), **(store.get(entry['name']) or {'stage': 'idle'})}
            for entry in load_config()]
