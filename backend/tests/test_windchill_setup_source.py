"""Source setup for the Windchill poller: create, approve, verify, with a fake data pipeline."""
import httpx
import pytest

from backend.windchill_mcp import setup_source

TOKEN = 'approval-token-value'
READ_TOKEN = 'read-token-value'
OWNER = 'credential:SPEED_EVENT_TOKEN'


class FakePipeline:
    def __init__(self, exists=False, approve_status=200, owner=OWNER):
        self.sources = {}
        self.calls = []
        self.approve_status = approve_status
        if exists:
            self.sources['windchill-changes'] = {'source_id': 'windchill-changes', 'owner': owner,
                                                  'lifecycle_state': 'draft', 'enabled': False}

    def handler(self, request):
        self.calls.append((request.method, request.url.path, request.headers.get('authorization')))
        path = request.url.path
        if request.method == 'POST' and path == '/api/v1/pipeline/speed/sources':
            if 'windchill-changes' in self.sources:
                return httpx.Response(409, json={'detail': 'Speed-path source already exists'})
            sid = 'windchill-changes'
            self.sources[sid] = {'source_id': sid, 'owner': OWNER, 'lifecycle_state': 'draft', 'enabled': False}
            return httpx.Response(201, json=self.sources[sid])
        if request.method == 'POST' and path.endswith('/approve'):
            if self.approve_status != 200:
                return httpx.Response(self.approve_status, json={'detail': 'x'})
            source = self.sources['windchill-changes']
            source.update(lifecycle_state='approved', enabled=True)
            return httpx.Response(200, json=source)
        if request.method == 'GET' and path == '/api/v1/pipeline/speed/sources':
            return httpx.Response(200, json={'sources': list(self.sources.values())})
        return httpx.Response(404)


def _run(pipeline, **overrides):
    args = dict(base='http://127.0.0.1:8019', token=TOKEN, read_token=READ_TOKEN, source_id='windchill-changes',
                owner=OWNER, transport=httpx.MockTransport(pipeline.handler))
    args.update(overrides)
    return setup_source.register_source(**args)


def test_new_source_is_created_then_approved_and_verified():
    pipeline = FakePipeline()
    source = _run(pipeline)
    assert source['lifecycle_state'] == 'approved' and source['enabled'] is True
    assert [call[:2] for call in pipeline.calls] == [
        ('POST', '/api/v1/pipeline/speed/sources'),
        ('POST', '/api/v1/pipeline/speed/sources/windchill-changes/approve'),
        ('GET', '/api/v1/pipeline/speed/sources')]


def test_existing_source_is_approved_without_creating_it_again():
    pipeline = FakePipeline(exists=True)
    source = _run(pipeline)
    assert source['enabled'] is True
    assert ('POST', '/api/v1/pipeline/speed/sources/windchill-changes/approve') in [call[:2] for call in pipeline.calls]


def test_writes_use_the_approval_token_and_the_listing_uses_the_read_token():
    pipeline = FakePipeline()
    _run(pipeline)
    writes = [call for call in pipeline.calls if call[0] == 'POST']
    reads = [call for call in pipeline.calls if call[0] == 'GET']
    assert writes and all(call[2] == f'Bearer {TOKEN}' for call in writes)
    assert reads and all(call[2] == f'Bearer {READ_TOKEN}' for call in reads)


def test_missing_read_token_is_refused_before_any_call():
    pipeline = FakePipeline()
    with pytest.raises(setup_source.SetupError, match='GRAPH_READ_TOKEN'):
        _run(pipeline, read_token='')
    assert pipeline.calls == []


@pytest.mark.parametrize('bad', ['Windchill_Changes', 'ab', '1-changes', 'x' * 64, 'a b'])
def test_invalid_source_ids_are_refused_before_any_call(bad):
    pipeline = FakePipeline()
    with pytest.raises(setup_source.SetupError, match='source_id'):
        _run(pipeline, source_id=bad)
    assert pipeline.calls == []


def test_owner_is_required():
    with pytest.raises(setup_source.SetupError, match='owner'):
        _run(FakePipeline(), owner='  ')


def test_missing_token_is_reported_without_calls():
    pipeline = FakePipeline()
    with pytest.raises(setup_source.SetupError, match='not set'):
        _run(pipeline, token='')
    assert pipeline.calls == []


def test_failed_approval_is_reported_and_the_token_is_not_in_the_message():
    pipeline = FakePipeline(approve_status=403)
    with pytest.raises(setup_source.SetupError, match='HTTP 403') as info:
        _run(pipeline)
    assert TOKEN not in str(info.value)


def test_source_with_a_different_owner_is_refused():
    pipeline = FakePipeline(exists=True, owner='someone-else')
    with pytest.raises(setup_source.SetupError, match='different owner'):
        _run(pipeline)


def test_main_reports_missing_token_as_exit_code_2(monkeypatch, capsys):
    monkeypatch.delenv('SPEED_PATH_APPROVAL_TOKEN', raising=False)
    assert setup_source.main(['--owner', OWNER]) == 2
    assert 'not set' in capsys.readouterr().err


def test_main_reports_missing_read_token_as_exit_code_2(monkeypatch, capsys):
    monkeypatch.setenv('SPEED_PATH_APPROVAL_TOKEN', TOKEN)
    monkeypatch.delenv('GRAPH_READ_TOKEN', raising=False)
    assert setup_source.main(['--owner', OWNER]) == 2
    assert 'GRAPH_READ_TOKEN' in capsys.readouterr().err
