"""The EIF service port standard is 8010-8019, defined once in deploy/infra/deployment/services.json."""
import json
import os
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / 'deploy' / 'infra' / 'deployment' / 'services.json'
SCANNED = ('backend', 'deploy', 'frontend/src', 'config', 'docs', 'README.md', 'INSTALLATION.md')
SKIP_DIRS = {'.dt_venv', 'node_modules', 'dist', '__pycache__', 'audits'}
SKIP_NAMES = {'test_service_port_standard.py'}
HISTORICAL = re.compile(r'(cleanup-2026|inventory-2026)')
PORT_811X = re.compile(r'\b811[0-9]\b')
ORDER = ['schema-sets', 'ontology', 'agentic', 'graph', 'ingestion', 'oslc', 'catalog', 'data-products', 'ceim', 'data-pipeline']


class ServicePortStandardTests(unittest.TestCase):
    def test_manifest_uses_the_standard_range_in_routing_order(self):
        services = json.loads(MANIFEST.read_text(encoding='utf-8'))['services']
        self.assertEqual([s['id'] for s in services], ORDER)
        self.assertEqual([s['port'] for s in services], list(range(8010, 8020)))

    def test_no_file_uses_the_retired_811x_range(self):
        offenders = []
        for top in SCANNED:
            base = ROOT / top
            paths = [base] if base.is_file() else [Path(d) / f for d, dirs, files in os.walk(base)
                                                  for f in files if not (set(Path(d).parts) & SKIP_DIRS)] if base.exists() else []
            for path in paths:
                if path.name in SKIP_NAMES or HISTORICAL.search(path.name) or path.suffix in {'.png', '.jpg', '.zip', '.pdf', '.jar', '.pptx', '.docx', '.ico', '.svg'}:
                    continue
                try:
                    text = path.read_text(encoding='utf-8')
                except (UnicodeDecodeError, OSError):
                    continue
                for number, line in enumerate(text.splitlines(), 1):
                    if PORT_811X.search(line):
                        offenders.append(f'{path.relative_to(ROOT)}:{number}: {line.strip()[:100]}')
        self.assertEqual(offenders, [], '\n'.join(offenders[:40]))

    def test_tools_do_not_default_to_the_legacy_port_8000(self):
        offenders = []
        for path in [*(ROOT / 'deploy' / 'tools').rglob('*.py'),
                     *(ROOT / 'deploy' / 'standalone' / 'ontology_agentic_service').rglob('*.py')]:
            if 'tests' in path.parts and path.name != 'test_upload.py':
                continue
            for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
                if '127.0.0.1:8000' in line or 'localhost:8000' in line:
                    offenders.append(f'{path.relative_to(ROOT)}:{number}: {line.strip()[:100]}')
        self.assertEqual(offenders, [], '\n'.join(offenders))

    def test_mbse_readme_uses_placeholders_not_site_values(self):
        text = (ROOT / 'backend' / 'plugins' / 'mbse_plugin' / 'README.md').read_text(encoding='utf-8')
        self.assertNotIn('10.0.2.16', text)
        self.assertNotIn('E:\\App\\PMem\\.env.local', text)
        self.assertIn('<EIF_SERVER_IP>', text)


if __name__ == '__main__':
    unittest.main()
