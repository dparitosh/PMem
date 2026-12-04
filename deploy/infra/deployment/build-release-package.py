"""Package tracked source files, excluding workstation evidence and runtime data."""
import argparse
from pathlib import Path, PurePosixPath
import subprocess
import zipfile
import hashlib
import json

EXCLUDED = {'.git', '.codex', 'logs', 'ontology_uploads', 'uploads',
            'node_modules', '__pycache__', '.pytest_cache', '.release-test-tmp',
            '.dt_venv', '.venv', 'venv', '.mypy_cache', '.ruff_cache', 'release-dist',
            '.codex-build', '.codex-pptx-build', '.pptx-review-build',
            '.vite', '.vite-temp', '.cache', 'audit-shots', 'release-evidence', 'target',
            'outputs', 'deliverables'}

DEVELOPMENT_ONLY = {'deploy/scripts/load_ontology_to_neo4j.py',
                    'deploy/scripts/load_mbse_xmi_instances.py', 'deploy/scripts/load_xpdmxml_instances.py',
                    'deploy/scripts/generate_lifecycle_demo.py', 'deploy/scripts/generate_engineering_demo.py',
                    'deploy/scripts/synthetic_analytics.py', 'deploy/scripts/synthetic-kpis.example.json',
                    'deploy/scripts/Test-SyntheticAnalytics.ps1', 'deploy/infra/windows/test-eif-demo-readiness.ps1'}

CUSTOMER_EXCLUDED = {'docs/QIF3.0-2018-ANSI.pdf', 'docs/customer-release-cleanup-2026-10-10.json',
                     'main.py', 'pytest.ini', 'test_upload.xsd',
                     # Repository maintainer tools (not part of any installation or operation step).
                     'deploy/tools/code_graph_audit.py', 'deploy/tools/package_engineering_ods.py',
                     'deploy/scripts/render_environment_reference.py'}

# Offline developer regression scripts with stubbed services. No installation,
# update or diagnostic script calls them and no customer document references them.
DEVELOPER_SELF_TESTS = {
    'deploy/infra/deployment/' + name for name in (
        'test-api-key-production.ps1', 'test-config-generation.ps1', 'test-eif-lifecycle.ps1',
        'test-existing-config-audit.ps1', 'test-frontend-config-validation.ps1',
        'test-gateway-diagnostic-contract.ps1', 'test-integration-release-blockers.ps1',
        'test-listener-inspection.ps1', 'test-neo4j-preflight-config.ps1', 'test-ollama-diagnostic.ps1',
        'test-readiness-probe-diagnostic.ps1', 'test-service-profile.py')
} | {
    'deploy/infra/windows/' + name for name in (
        'test-eif-routing.ps1', 'test-eif-update.ps1', 'test-frontend-build-routing.ps1',
        'test-gateway-installation.ps1', 'test-install-checkpoints.ps1', 'test-install-prerequisites.ps1',
        'test-local-frontend-ownership.ps1', 'test-runtime-config.ps1', 'test-service-runtime-profiles.ps1',
        'test-setup-config.ps1', 'test-setup-preflight.ps1', 'test-stale-tracking.ps1',
        'test-startup-control.ps1', 'test-upgrade-flow.ps1')
}


def allowed(name):
    path = PurePosixPath(name)
    # Authoring and generated demonstration assets are never customer runtime inputs.
    if path.parts[:2] in {('backend', 'tests'), ('docs', 'demo-narratives')} or path.parts[:3] in {
            ('deploy', 'scripts', 'presentations'), ('deploy', 'scripts', 'videos'), ('deploy', 'scripts', 'recordings'),
            ('deploy', 'tools', 'video'), ('deploy', 'tools', 'recording'), ('deploy', 'tools', 'documentation'),
            ('deploy', 'tools', 'tests')}:
        return False
    if path.parts[:4] == ('backend', 'plugins', 'computer_oem_npi', 'tests') or path.parts[:3] == ('backend', 'Services', 'tests') or (path.parts[0] == 'frontend' and (name.endswith('.test.js') or name.endswith('.spec.js'))):
        return False
    if name in DEVELOPMENT_ONLY or path.parts[:3] == ('deploy', 'tools', 'import') or name == 'frontend/tools/check_backend.js':
        return False
    # Licensed standards, repository test harnesses and internal audit records
    # are not customer runtime inputs. Standalone toolkits under deploy/standalone
    # keep their own documented acceptance tests.
    if name in CUSTOMER_EXCLUDED or name in DEVELOPER_SELF_TESTS or path.parts[:4] == ('deploy', 'infra', 'windows', 'semantic-bridge'):
        return False
    if path.parts[:2] in {('frontend', 'tests'), ('docs', 'audits')}:
        return False
    if 'tests' in path.parts and path.parts[:2] != ('deploy', 'standalone'):
        return False
    return (not any(part in EXCLUDED or part.startswith('.dt_venv-') for part in path.parts)
            and path.name not in {'.env', '.env.local', '.env.production', '.env.development', '.env.test'}
            and not path.name.endswith('.local')
            and not (path.name.startswith('.env') and not path.name.endswith(('.example', '.sample')))
            and path.suffix.lower() not in {'.log', '.pyc', '.pyo'})


def package(root, output=None):
    root = Path(root).resolve()
    entries = subprocess.check_output(['git', 'ls-files', '--stage', '-z'], cwd=root).decode('utf-8').split('\0')
    tracked = []
    for entry in entries:
        if not entry:
            continue
        metadata, name = entry.split('\t', 1)
        if metadata.split()[0] == '160000':
            print(f'Excluded Git reference (not packaged source): {name}')
            continue
        if metadata.split()[2] != '0':
            raise ValueError('Resolve Git merge conflicts before packaging')
        tracked.append(name)
    files = [name for name in tracked if name and allowed(name)]
    required = {'INSTALLATION.md', 'deploy/install-eif.ps1', 'deploy/infra/deployment/services.json',
                'ontology/bill_of_characteristics.ttl', 'ontology/qif_ap242_boc_alignment.ttl'}
    if not required.issubset(files):
        raise ValueError('Tracked release is missing required installation or ontology assets')
    if (root/'backend/ontology_service/owl_dl.py').exists():
        foundation_files = {'backend/ontology_service/offline_imports.py','backend/ontology_service/owl_dl.py','backend/ontology_service/foundation.py',
            'backend/ontology_service/resources/foundation/manifest.json',
            'backend/ontology_service/resources/foundation/ido-core-4.2.ttl',
            'backend/ontology_service/resources/foundation/depo-business-core.ttl',
            'backend/ontology_service/resources/foundation/NOTICE.md',
            'backend/ontology_service/resources/reasoner/manifest.json',
            'deploy/infra/reasoner/THIRD_PARTY.md','deploy/infra/reasoner/pom.xml','deploy/infra/reasoner/build.ps1',
            'deploy/infra/reasoner/src/main/java/org/depo/reasoner/Main.java'}
        if not foundation_files.issubset(files): raise ValueError('Track the complete embedded foundation/reasoner source and notices before packaging')
        foundation_dir = root/'backend/ontology_service/resources/foundation'
        foundation = json.loads((foundation_dir/'manifest.json').read_text())
        for module in foundation.get('modules', []):
            for key, digest_key in [('file', 'sha256'), ('license_file', 'license_sha256')]:
                name = module[key]
                path = (foundation_dir / name).resolve()
                relative = 'backend/ontology_service/resources/foundation/' + name
                if (not path.is_relative_to(foundation_dir.resolve()) or relative not in files or
                        hashlib.sha256(path.read_bytes()).hexdigest() != module[digest_key]):
                    raise ValueError('Track the complete verified foundation module and license before packaging')
        for filename, expected in [('ido-core-4.2.ttl',foundation['sha256']),('depo-business-core.ttl',foundation['depo_module_sha256'])]:
            if hashlib.sha256((foundation_dir/filename).read_bytes()).hexdigest() != expected:
                raise ValueError('Embedded foundation checksum mismatch; restore the reviewed resource')
        imports_dir=root/'backend/ontology_service/resources/imports'
        imports=json.loads((imports_dir/'manifest.json').read_text(encoding='utf-8'))
        for name in ['manifest.json','NOTICE.txt',*[item['file'] for item in imports['documents']]]:
            path=(imports_dir/name).resolve()
            if not path.is_relative_to(imports_dir.resolve()) or path.is_symlink() or not path.is_file() or path.relative_to(root).as_posix() not in files:
                raise ValueError('Track the complete offline import catalog and notices before packaging')
        for item in imports['documents']:
            if hashlib.sha256((imports_dir/item['file']).read_bytes()).hexdigest()!=item['sha256']:
                raise ValueError('Offline import checksum mismatch')
        jar_name = 'backend/ontology_service/resources/reasoner/depo-owl-dl.jar'
        jar = root/jar_name
        reasoner = json.loads((jar.parent/'manifest.json').read_text(encoding='utf-8-sig'))
        if not jar.is_file() or jar.is_symlink() or hashlib.sha256(jar.read_bytes()).hexdigest() != reasoner['sha256']:
            raise ValueError('Build the verified OWL-DL worker before creating a customer release')
        source = root/'deploy/infra/reasoner/src/main/java/org/depo/reasoner/Main.java'
        if hashlib.sha256(source.read_bytes()).hexdigest() != reasoner.get('source_sha256'):
            raise ValueError('Build the verified OWL-DL worker for this exact Java source before creating a customer release')
        files = sorted(set(files) | {jar_name})
    for name in files:
        path = root / name
        if not path.resolve().is_relative_to(root) or not path.is_file() or path.is_symlink():
            raise ValueError(f'Release source is missing or unsafe: {name}')
    if output:
        # Do not mix modified tracked files with an incomplete tracked file list.
        status = subprocess.check_output(['git', 'status', '--porcelain', '--untracked-files=all', '-z'], cwd=root)
        if status.strip():
            raise ValueError('Commit the complete reviewed change set before creating a customer ZIP; working tree is not clean')
        output = Path(output).resolve()
        if output.exists():
            raise ValueError('Output already exists; choose a new ZIP filename')
        output.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(output, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
            for name in files:
                archive.write(root / name, name)
    print(f'PASS: {len(files)} tracked release files; runtime data and development evidence excluded.')
    return files


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', help='New ZIP path; omit to check file selection only')
    args = parser.parse_args()
    package(Path(__file__).resolve().parents[3], args.output)
