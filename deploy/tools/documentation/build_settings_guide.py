"""Write config/deployment.env.example and docs/installation/SETTINGS_REFERENCE.md from config/settings-catalog.txt.

  python deploy/tools/documentation/build_settings_guide.py [--check]

--check writes nothing and fails when either file differs from the catalogue.
"""
from __future__ import annotations

import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CATALOG = ROOT / 'config/settings-catalog.txt'
TEMPLATE = ROOT / 'config/deployment.env.example'
GUIDE = ROOT / 'docs/installation/SETTINGS_REFERENCE.md'
ACTIONS = {'enter': 'You enter it', 'choose': 'Check the default', 'auto': 'Setup creates it', 'keep': 'Leave it'}


def load(path: Path = CATALOG) -> list[dict]:
    groups: list[dict] = []
    for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        if not line.strip() or line.startswith(';'):
            continue
        if line.startswith('['):
            key, _, title = line[1:].partition(']')
            groups.append({'id': key, 'title': title.strip(), 'intro': '', 'on': '', 'needs': [], 'settings': []})
            continue
        prefix = line.partition(': ')[0]
        if prefix in ('intro', 'on', 'needs'):
            value = line.partition(': ')[2].strip()
            groups[-1][prefix] = value.split() if prefix == 'needs' else value
            continue
        parts = [part.strip() for part in line.split(' | ')]
        if len(parts) != 5 or parts[2] not in ACTIONS:
            raise ValueError(f'{path.name} line {number}: expected NAME | default | action | what | enter')
        name, default, action, what, enter = parts
        groups[-1]['settings'].append({'name': name.lstrip('#'), 'commented': name.startswith('#'),
                                       'default': '' if default == '-' else default, 'action': action, 'what': what, 'enter': enter})
    names = [s['name'] for g in groups for s in g['settings']]
    repeated = {name for name in names if names.count(name) > 1}
    if repeated:
        raise ValueError(f'Settings listed twice: {sorted(repeated)}')
    return groups


def _comment(text: str) -> list[str]:
    return textwrap.wrap(text, 108, initial_indent='# ', subsequent_indent='#   ', break_long_words=False, break_on_hyphens=False)


def template(groups: list[dict]) -> str:
    out = ['# EIF server settings. Setup creates .env.local from this template and fills in your answers.',
           '# To change a setting later: edit .env.local, double-click Check-EIF-Settings.cmd, then Restart EIF.',
           '# You normally need sections 1 to 3 only. A line that starts with "# NAME=" is off: remove "# " to use it.',
           '# Keep .env.local private; it holds passwords and keys. Never commit it.',
           '# Generated from config/settings-catalog.txt; edit the catalogue, not this template.']
    for group in groups:
        out += ['', '# ' + '=' * 78, f"# {group['title']}", *_comment(group['intro']), '# ' + '=' * 78]
        for item in group['settings']:
            out += ['', *_comment(item['what'])]
            if item['enter'].rstrip('.') != 'Keep':
                out += _comment('Enter: ' + item['enter'])
            out.append(('# ' if item['commented'] else '') + f"{item['name']}={item['default']}")
    return '\n'.join(out) + '\n'


def _cell(text: str) -> str:
    return text.replace('|', '\\|').replace('<', '&lt;').replace('>', '&gt;')


def guide(groups: list[dict]) -> str:
    total = sum(len(g['settings']) for g in groups)
    out = ['# EIF settings: what to enter and why', '',
           f'This page explains all {total} settings of the root `.env.local`. It is part of installation step 2.3 in '
           '[INSTALLATION.md](../../INSTALLATION.md#step-23-check-your-settings). It is generated from `config/settings-catalog.txt`, '
           'the same source as the comments inside `.env.local`.', '',
           '**You do not have to read all of it.** Setup asks for sections 1 and 3 and fills in the rest. Look up a setting here when '
           '`Check-EIF-Settings.cmd` names it, or when you turn on an optional feature.', '',
           '| Who | Meaning |', '| --- | --- |',
           '| **You enter it** | No usable default. You get the value from the person named in the last column. |',
           '| **Check the default** | A working default. Change it only if the last column says your site differs. |',
           '| **Setup creates it** | Never type or copy it. |',
           '| **Leave it** | Change it only when an error message or support names it. |', '',
           'Change a setting: edit `.env.local`, double-click `Check-EIF-Settings.cmd`, then choose **Restart** in `deploy\\Setup-EIF.cmd`. '
           'A default in brackets is an example; that setting is off until you remove `# ` in front of it.']
    for group in groups:
        out += ['', f"## {group['title']}", '', group['intro'], '', '| Setting | Who | What it does | What to enter | Default |', '| --- | --- | --- | --- | --- |']
        for item in group['settings']:
            default = f"`{item['default']}`" if item['default'] else 'empty'
            if item['commented']:
                default = f'({default})'
            if item['action'] == 'auto':
                default = 'created'
            out.append(f"| `{item['name']}` | {ACTIONS[item['action']]} | {_cell(item['what'])} | {_cell(item['enter'])} | {default.replace('|', chr(92) + '|')} |")
    out += ['', '## Names not listed here', '',
            'The code has further internal limits with safe defaults. They are not needed for an installation. `<KEY NAME>_ACTOR` and '
            '`<KEY NAME>_EXPIRES_AT` set the person and the end date of one key of section 7. `EIF_GATEWAY_<SERVICE>_PATH` changes one '
            'path behind a gateway ([API gateway setup](API_GATEWAY_SETUP.md)). Service addresses (`..._SERVICE_URL`) are derived from '
            'section 2 or 5; do not set them by hand. Browser settings are in `frontend/.env.local` and normally need no change.', '']
    return '\n'.join(out)


def main() -> int:
    groups = load()
    stale = []
    for path, text in ((TEMPLATE, template(groups)), (GUIDE, guide(groups))):
        if '--check' in sys.argv[1:]:
            if not path.is_file() or path.read_text(encoding='utf-8') != text:
                stale.append(str(path.relative_to(ROOT)))
        else:
            path.write_text(text, encoding='utf-8', newline='\n')
    if stale:
        print('Out of date, run build_settings_guide.py: ' + ', '.join(stale))
        return 1
    print(f"Settings guide ok: {sum(len(g['settings']) for g in groups)} settings in {len(groups)} sections.")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
