import ast, unittest, os, hmac
from unittest.mock import patch
from types import SimpleNamespace
from pathlib import Path
from backend.depo_platform.openapi_contract import credential_profiles
class GraphAccessTest(unittest.TestCase):
    def test_access_requires_read_identity_without_graph_query(self):
        tree=ast.parse(Path('backend/graph_service/router.py').read_text(encoding='utf-8'))
        node=next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name=='access')
        def graph_read_identity(): pass
        scope={'Depends':lambda dependency:dependency, 'graph_read_identity':graph_read_identity}
        node.decorator_list=[]
        exec(compile(ast.Module(body=[node],type_ignores=[]),'access','exec'),scope)
        self.assertEqual(scope['access']('reader'), {'status':'authorized','service':'graph'})
        self.assertEqual(scope['access'].__defaults__, (graph_read_identity,))
        self.assertEqual(credential_profiles(scope['access'], [graph_read_identity],method='GET',path='/graph/access'),['GRAPH_READ_TOKEN'])
    def test_authentication_distinguishes_configuration_header_and_mismatch(self):
        from fastapi import HTTPException
        from backend.depo_platform import authorization
        env={'AUTH_MODE':'token','DEPO_CREDENTIAL_STORE':'environment'}
        with patch.dict(os.environ, {**env,'GRAPH_READ_TOKEN':' correct '}, clear=True),              patch.object(authorization,'require_active_token',lambda key: None):
            self.assertEqual(authorization.graph_read_identity(SimpleNamespace(headers={'authorization':'Bearer correct'})), 'service-token-reader')
            for headers, message in [({}, 'header is missing'), ({'authorization':'Bearer wrong'}, 'does not match')]:
                with self.assertRaises(HTTPException) as caught:
                    authorization.graph_read_identity(SimpleNamespace(headers=headers))
                self.assertEqual(caught.exception.status_code, 403)
                self.assertIn(message, caught.exception.detail)
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(HTTPException) as caught:
                authorization.graph_read_identity(SimpleNamespace(headers={'authorization':'Bearer correct'}))
            self.assertEqual(caught.exception.status_code, 503)
            self.assertIn('not configured', caught.exception.detail)

    def test_frontend_checks_authorization_separately(self):
        shell=Path('frontend/src/app/AppShell.js').read_text(encoding='utf-8')
        verification=Path('frontend/src/services/readAccessVerification.js').read_text(encoding='utf-8')
        self.assertIn('await verifyStoredAccess(', shell)
        self.assertIn("'/auth/access'", verification)
        self.assertNotIn('getOverview(', shell)
if __name__=='__main__': unittest.main()
