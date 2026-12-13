"""The settings template and reference come from one catalogue, and every setting in it is real."""
import importlib.util
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('settings_guide', ROOT / 'deploy/tools/documentation/build_settings_guide.py')
guide = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guide)
GROUPS = guide.load()
SETTINGS = {item['name']: item for group in GROUPS for item in group['settings']}


def test_template_and_reference_match_the_catalogue():
    assert guide.TEMPLATE.read_text(encoding='utf-8') == guide.template(GROUPS)
    assert guide.GUIDE.read_text(encoding='utf-8') == guide.guide(GROUPS)


def test_every_setting_says_what_it_does_and_what_to_enter():
    assert all(len(item['what']) > 8 and item['enter'] for item in SETTINGS.values())


def test_every_setting_is_used_by_the_code():
    tracked = subprocess.check_output(['git', 'ls-files', 'backend', 'deploy', 'frontend'], cwd=ROOT, text=True).splitlines()
    skipped = ('/tests/', 'test-', 'retired-files', 'documentation/')
    text = '\n'.join((ROOT / name).read_text(encoding='utf-8', errors='ignore') for name in tracked
                     if name.endswith(('.py', '.ps1', '.json', '.mjs', '.js')) and not any(part in name for part in skipped) and (ROOT / name).is_file())
    # Names the code builds from a prefix and an ending.
    built = re.compile(r'(OPENAI|MISTRAL|ANTHROPIC|UNSTRUCTURED_(OPENAI|MISTRAL))_(API_KEY|MODEL|BASE_URL|EMBED_MODEL)|WINDCHILL_STATES_[A-Z_]+|EIF_REST_SECRET_[A-Z]+')
    unused = [name for name in SETTINGS if not re.search(rf'\b{name}\b', text) and not built.fullmatch(name)]
    assert unused == []


def test_defaults_are_safe_and_belong_to_no_site():
    template = guide.TEMPLATE.read_text(encoding='utf-8')
    assert 'azdt' not in template
    for name in ('WINDCHILL_MCP_ENABLED', 'WINDCHILL_ATTACH_ENABLED', 'WINDCHILL_ATTRIBUTE_WRITE_ENABLED', 'WINDCHILL_ESCAPE_WRITE_ENABLED',
                 'WINDCHILL_AUTO_APPROVE', 'EIF_ALLOW_INSECURE_LOCAL_AUTH', 'ALLOW_INSECURE_INTERNAL_HTTP'):
        assert SETTINGS[name]['default'] == 'false'


def test_installer_creates_the_schema_the_settings_name():
    installer = (ROOT / 'deploy/infra/windows/install-oneclick.ps1').read_text(encoding='utf-8')
    assert 'eif_schema=$Schema' in installer and 'eif_schema=semantic' not in installer


def test_links_in_the_installation_guides_resolve():
    broken = []
    for name in ('INSTALLATION.md', 'config/README.md', 'docs/installation/CONFIGURATION.md', 'docs/installation/SETTINGS_REFERENCE.md'):
        page = ROOT / name
        for target in re.findall(r'\]\((?!https?:)([^)\s]+)\)', page.read_text(encoding='utf-8')):
            file, _, anchor = target.partition('#')
            linked = (page.parent / file).resolve() if file else page
            if not linked.exists():
                broken.append(f'{name}: {target}')
            elif anchor and linked.suffix == '.md':
                headings = re.findall(r'(?m)^#+ (.+?)\s*$', linked.read_text(encoding='utf-8'))
                if anchor not in {re.sub(r'[^\w\- ]', '', heading.lower()).replace(' ', '-') for heading in headings}:
                    broken.append(f'{name}: {target}')
    assert broken == []
