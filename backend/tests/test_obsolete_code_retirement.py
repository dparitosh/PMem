"""Executable retirement checks: old entry points are gone."""
import ast
import json
from pathlib import Path


def test_document_retirement_handlers_have_no_unreachable_processing():
    tree=ast.parse(Path('backend/Services/documents_api.py').read_text(encoding='utf-8'))
    for node in tree.body:
        if isinstance(node,ast.AsyncFunctionDef) and node.name in {'upload_documents','upload_single_document'}:
            assert len(node.body)==2  # Retirement explanation and HTTP 410 only.
            assert isinstance(node.body[-1],ast.Raise)


def test_old_single_process_host_is_gone_and_removed_on_upgrade():
    removed=['main.py','backend/main.py','backend/legacy/companion_routes.py','backend/qif/worker.py','backend/Services/step_0_generate_ontology.py']
    listed={item['path'] for item in json.loads(Path('deploy/infra/deployment/retired-files.json').read_text(encoding='utf-8'))['files']}
    for path in removed:
        assert not Path(path).exists() and path in listed
