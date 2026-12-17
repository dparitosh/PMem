"""Instance linking for Windchill data: governed import, then a Bridge link preview; nothing is published."""
import asyncio
import json

import httpx

from backend.windchill_mcp import instance_link

RECORDS = {'change_number': '10027', 'name': 'Outer race micro slip', 'state': 'AI_PENDING',
           'entities': [{'source_type': 'ChangeRequest', 'source_id': '10027', 'attributes': {'state': 'AI_PENDING'}},
                        {'source_type': 'Part', 'source_id': 'ASM-ROT-1500', 'attributes': {'name': 'Rotor', 'revision': 'C.1'}},
                        {'source_type': 'Part', 'source_id': 'SHAFT-1500', 'attributes': {'name': 'Shaft', 'revision': 'B'}}],
           'relationships': [{'source_type': 'AffectedObject', 'source_id': '10027', 'target_id': 'SHAFT-1500'},
                             {'source_type': 'PartUse', 'source_id': 'ASM-ROT-1500', 'target_id': 'SHAFT-1500'}]}
OLDER = {**RECORDS, 'state': 'OPEN'}


def events():
    return [({'event_id': 'new'}, RECORDS), ({'event_id': 'old'}, OLDER)]


class Settings:
    ontology_id, write_token, read_token = 'windchill_ap242', 'w', 'r'
    ingestion_base, agentic_base = 'http://ingest/api/v1', 'http://agentic'


def test_the_import_file_carries_parts_bom_and_affected_parts_as_named_links():
    from backend.ingestion_service.record_mapping import map_file
    document = instance_link.build_document(instance_link._records(events))
    assert document['ChangeRequest'][0]['state'] == 'AI_PENDING'          # newest event wins
    mapped = map_file('windchill-instances.json', json.dumps(document).encode(), None)
    links = {(e['from_props']['id'], e['type'], e['to_props']['id']) for e in mapped['relationships']}
    assert ('ASM-ROT-1500', 'uses_part', 'SHAFT-1500') in links and ('10027', 'affected_part', 'SHAFT-1500') in links
    assert not mapped['unresolved']


def test_cycle_imports_then_requests_a_preview_and_never_publishes():
    calls, status = [], {'value': 'processing'}

    def handler(request):
        calls.append((request.method, request.url.path, request.headers['authorization']))
        if request.url.path.endswith('/import/changes'):
            return httpx.Response(201, json={'task_id': 'task-1'})
        if request.url.path.endswith('/import/upload'):
            assert b'name="source_mapping"' in request.content and b'detect' in request.content
            return httpx.Response(200, json={'task_id': 'task-1'})
        if '/import/status/' in request.url.path:
            return httpx.Response(200, json={'status': status['value']})
        if request.url.path.endswith('/bridge/previews'):
            assert json.loads(request.content) == {'ontology_id': 'windchill_ap242', 'import_task_id': 'task-1'}
            return httpx.Response(201, json={'job_id': 'bridge-preview-1'})
        raise AssertionError(request.url.path)

    transport, state = httpx.MockTransport(handler), {}
    run = lambda: asyncio.run(instance_link.cycle(state, Settings(), read_events=events, transport=transport))
    assert run().startswith('import task-1 started')
    assert run().startswith('waiting for import task-1')
    status['value'] = 'ready_for_commit'
    assert 'bridge-preview-1' in run()
    assert run().startswith('up to date')                                   # same content: nothing sent again
    assert not any('publish' in path for _, path, _ in calls)
    assert {auth for _, path, auth in calls if 'changes' in path or 'upload' in path} == {'Bearer w'}


def test_failed_import_and_missing_settings_are_reported():
    class NoOntology(Settings):
        ontology_id = ''
    assert 'WINDCHILL_INSTANCE_LINK_ONTOLOGY' in asyncio.run(instance_link.cycle({}, NoOntology(), read_events=events))
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={'status': 'failed'}))
    state = {'instance_link': {'stage': 'importing', 'import_task_id': 't', 'digest': 'd'}}
    assert 'failed' in asyncio.run(instance_link.cycle(state, Settings(), read_events=events, transport=transport))
    assert state['instance_link']['stage'] == 'failed'


def test_poller_setting_is_off_by_default(monkeypatch):
    from backend.windchill_mcp import poller
    env = {'WINDCHILL_MCP_ENABLED': 'true', 'WINDCHILL_MCP_URL': 'https://wc.example/mcp', 'EIF_PLM_SOURCE_ID': 's', 'SPEED_EVENT_TOKEN': 't'}
    assert poller.Settings.from_env(env).instance_link_enabled is False
    assert poller.Settings.from_env({**env, 'WINDCHILL_INSTANCE_LINK_ENABLED': 'true'}).instance_link_enabled is True
