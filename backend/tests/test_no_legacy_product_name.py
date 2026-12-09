"""The product is EIF. "depo" may remain only in stored identifiers, hash-bound names and upgrade compatibility."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKIP = {
    'deploy/infra/deployment/retired-files.json',          # exact paths of files removed on upgrade
    'docs/customer-release-cleanup-2026-10-10.json',       # historical inventories
    'docs/repository-cleanup-2026-10-10.json',
    'backend/tests/test_no_legacy_product_name.py',
    # One-time browser storage migration from the former key prefix, and its test.
    'frontend/src/app/storageKeyMigration.js', 'frontend/src/app/storageKeyMigration.test.js',
    # Hash-verified embedded foundation module and the digest-verified OWL-DL reasoner sources.
    'backend/ontology_service/resources/foundation/depo-business-core.ttl',
    'deploy/infra/reasoner/src/main/java/org/depo/reasoner/Main.java',
}
ALLOWED = [
    # Stored identifiers (graphs, ontologies, data products, OSLC, Neo4j schema) - renaming breaks data.
    r'urn:depo:[\w:./#-]*', r'https?://[\w.-]*depo[\w.-]*', r'IAE-depo\.com', r'depo-onto\.local',
    r'depo\.example(?:\.org)?', r'depo\.local', r'depo\.customer\.example',
    r'DepoBridge(?:Publication|Mapping|Change)', r'idx_depo_\w+', r'depo_bridge_publication_id',
    # Hash- or digest-bound: foundation bundle, verified reasoner, deterministic submission run IDs.
    r'depo_module_\w+', r'depo-business-core(?:\.ttl)?', r'depo-owl-dl(?:\.jar|-)?', r'org[./]depo', r"'depo:' \+ kind",
    r'depo\.reasoner\.\w+', r'depo_legacy_archive_\d+',  # stored archive database name
    r'DEPO-owned business reference module', r'depo_compat_router', r'create_depo_compat_router',
    # Link to an existing deliverable file name (deliverables are not renamed).
    r'DEPO-Workflow-Audited\.pptx',
    # Upgrade compatibility: former setting names, session tokens, headers, process names, storage, units, folders.
    r"'depo-' \+ \$service\.id \+ \$suffix", r'former id prefix',
    # Pre-EIF history table: the guard must still recognise it to refuse legacy schemas.
    r'depo_schema_migrations',
    r'DEPO_[A-Z0-9_]*', r'depo_session_', r'x-depo-[a-z-]*', r'backend\\\.\(eif\|depo\)_platform', r'\(eif\|depo\)',
    r'\(\?:eif\|depo\)', r'backend\.depo_platform\.frontend_server', r'backend\.depo_platform', r'package rename',
    r"\[\\\"\?\)\?depo\(\[\.:\]\)", r"'depo[:.]'", r"'\[\"depo:'", r'depo\.service', r'\$HOME/depo',
]
ALLOWED_RE = re.compile('|'.join(f'(?:{pattern})' for pattern in ALLOWED))
LEGACY = re.compile(r'depo|Depo|DEPO')


def test_only_identifiers_and_compatibility_still_say_depo():
    offenders = []
    for name in subprocess.check_output(['git', 'ls-files'], cwd=ROOT, text=True).splitlines():
        path = ROOT / name
        if name in SKIP or not path.is_file() or path.suffix in {'.png', '.jpg', '.zip', '.pdf', '.jar', '.pptx', '.docx', '.ico', '.svg'}:
            continue
        try:
            text = path.read_text(encoding='utf-8')
        except UnicodeDecodeError:
            continue
        if not LEGACY.search(text):
            continue
        covered = [m.span() for m in ALLOWED_RE.finditer(text)]
        for match in LEGACY.finditer(text):
            if not any(start <= match.start() and match.end() <= end for start, end in covered):
                line = text.count('\n', 0, match.start()) + 1
                offenders.append(f'{name}:{line}: {text.splitlines()[line - 1].strip()[:100]}')
    assert offenders == [], '\n'.join(offenders[:40])
