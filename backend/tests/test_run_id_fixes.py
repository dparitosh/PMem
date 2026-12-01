import ast
import asyncio
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace
import time
import unittest
from uuid import uuid4
from backend.agentic_service.workflow_control import checkpoint, WorkflowCancelled

class HTTPException(Exception):
    def __init__(self, status_code, detail, headers=None):
        self.status_code, self.detail, self.headers = status_code, detail, headers

class RunIds(unittest.TestCase):
    def namespace(self):
        self.observations = []
        self.records = []
        def start(**kw):
            record = {'run_id': 'agent-one', **kw}
            self.observations.append(record)
            return record, time.perf_counter()
        return {'Any': object, 'Request': object, '_agent_io': lambda fn, *a, **kw: asyncio.to_thread(fn, *a, **kw), 'sessions': SimpleNamespace(owner=lambda *a: 'owner'), 'asyncio': asyncio, 'time': time, 'os': __import__('os'), 'datetime': datetime, 'timezone': timezone, 'timedelta': timedelta, 'uuid4': uuid4,
            'plan': lambda value: {'requires_approval': False, 'tool': {'mutates': False}}, 'workflow_plan': lambda value: {'steps': []}, 'graph_read_identity': lambda request: None,
            'telemetry': SimpleNamespace(start=start, store=SimpleNamespace(put=lambda *a, **kw: None)), '_tool_span': lambda *a, **kw: None, '_finish_observation': lambda *a, **kw: None,
            '_now': lambda: datetime.now(timezone.utc).isoformat(), 'HTTPException': HTTPException,
            'catalog': SimpleNamespace(item=lambda *a: {'id': 'workflow', 'steps': []}), 'workflow_store': SimpleNamespace(put=lambda key, record: self.records.append(dict(record))),
            'logger': SimpleNamespace(exception=lambda *a, **kw: None, error=lambda *a, **kw: None, warning=lambda *a, **kw: None, info=lambda *a, **kw: None)}
    def load(self, name, namespace):
        namespace.setdefault("workflow_checkpoint", checkpoint)
        namespace.setdefault("WorkflowCancelled", WorkflowCancelled)
        namespace.setdefault("workflow_controls", SimpleNamespace(get=lambda key: None))
        tree = ast.parse(Path('backend/agentic_service/router.py').read_text(encoding='utf-8'))
        node = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == name)
        node.decorator_list = []
        from backend.tests.source_harness import real_globals; namespace.update({k: v for k, v in real_globals('backend/agentic_service/router.py').items() if k not in namespace})
        exec(compile(ast.Module(body=[node], type_ignores=[]), '<actual agent route>', 'exec', flags=__import__('__future__').annotations.compiler_flag), namespace)
        return namespace[name]
    def test_tool_id_returned_and_exposed_on_error(self):
        namespace = self.namespace()
        async def dispatch(*args): return {'tool_id': 'tool', 'result': {}}
        namespace['_dispatch'] = dispatch
        namespace['_workflow_owner'] = lambda *_: 'reader'  # owner resolution has its own tests
        request = SimpleNamespace(state=SimpleNamespace(request_id='request'))
        result = asyncio.run(self.load('run', namespace)({}, request))
        self.assertEqual(result['run_id'], 'agent-one')
        async def fail(*args): raise HTTPException(403, 'Denied')
        namespace['_dispatch'] = fail
        with self.assertRaises(HTTPException) as caught:
            asyncio.run(namespace['run']({}, request))
        self.assertEqual(caught.exception.headers['X-DEPO-Run-ID'], 'agent-one')
    def test_workflow_submission_uses_durable_worker(self):
        from unittest.mock import AsyncMock, patch
        import sys
        payload = {'workflow_id': 'workflow'}
        request = SimpleNamespace(state=SimpleNamespace(request_id='request'))
        enqueue = AsyncMock(return_value={'run_id':'run-one', 'status':'queued'})
        durable = SimpleNamespace(execution_mode=lambda: 'worker', enqueue=enqueue)
        namespace = self.namespace()
        namespace.update(__name__='backend.agentic_service.router', __package__='backend.agentic_service')
        with patch.dict(sys.modules, {'backend.agentic_service.durable_workflows': durable}):
            result = asyncio.run(self.load('run_workflow', namespace)(payload, request))
        enqueue.assert_awaited_once_with(payload, request)
        self.assertEqual(result, {'run_id':'run-one', 'status':'queued'})

if __name__ == '__main__': unittest.main()
