"""Opt-in plugin agents and tools for the agent catalog.

A plugin under backend/plugins/<folder>/plugin.json may declare an
``agent_catalog`` section:

    "agent_catalog": {
      "service": {"url_env": "MBSE_PLUGIN_URL", "token_env": "MBSE_PLUGIN_TOKEN"},
      "tools": [{"id": "mbse.import", "method": "POST", "path": "/imports", "mutates": true}],
      "agents": ["agents/mbse_agent.yaml"]
    }

Plugins are loaded only when their id is listed in EIF_PLUGINS_ENABLED
(comma-separated). With the setting blank the catalog is unchanged. Plugin
tools are HTTP tools on the service ``plugin:<id>``; mutating plugin tools
still need human approval through the normal plan gate.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

PLUGINS_ROOT = Path(__file__).resolve().parents[1] / 'plugins'
_ID = re.compile(r'^[a-z][a-z0-9-]{1,62}$')


def enabled_ids() -> list[str]:
    return [item.strip() for item in os.getenv('EIF_PLUGINS_ENABLED', '').split(',') if item.strip()]


def manifests(root: Path | None = None) -> list[tuple[Path, dict]]:
    wanted = set(enabled_ids())
    if not wanted:
        return []
    found = []
    for path in sorted((root or PLUGINS_ROOT).glob('*/plugin.json')):
        manifest = json.loads(path.read_text(encoding='utf-8'))
        if manifest.get('id') in wanted and isinstance(manifest.get('agent_catalog'), dict):
            found.append((path.parent, manifest))
    missing = wanted - {manifest['id'] for _, manifest in found}
    if missing:
        raise ValueError('Enabled plugins not found or without agent_catalog: ' + ', '.join(sorted(missing)))
    return found


def service_id(manifest: dict) -> str:
    return 'plugin:' + manifest['id']


def services(root: Path | None = None) -> dict[str, dict]:
    return {service_id(m): m['agent_catalog']['service'] for _, m in manifests(root)}


def _agent(root: Path, manifest: dict, relative: str) -> dict:
    import yaml
    spec = yaml.safe_load((root / relative).read_text(encoding='utf-8'))
    slug = re.sub(r'[^a-z0-9]+', '-', str(spec['name']).lower()).strip('-')
    return {'id': f"plugin-{manifest['id']}-{slug}", 'name': str(spec['name']).replace('_', ' '),
            'tools': list(spec['tools']), 'approval_required': bool(spec.get('approval_required', False)),
            'system_prompt': str(spec['system_prompt']).strip() or str(spec.get('description', '')),
            'plugin': manifest['id'], 'description': str(spec.get('description', ''))}


def extend(data: dict, root: Path | None = None) -> dict:
    loaded = manifests(root)
    if not loaded:
        return data
    tools, agents = list(data['tools']), list(data['agents'])
    for folder, manifest in loaded:
        if not _ID.match(manifest['id']):
            raise ValueError(f'Invalid plugin id: {manifest["id"]}')
        spec = manifest['agent_catalog']
        if not isinstance(spec.get('service', {}).get('url_env'), str):
            raise ValueError(f'Plugin {manifest["id"]} must name its service url_env')
        for tool in spec.get('tools', []):
            tools.append({'id': tool['id'], 'transport': 'openapi', 'service': service_id(manifest),
                          'method': tool['method'], 'path': tool['path'], 'mutates': bool(tool['mutates']),
                          'plugin': manifest['id'], **({'description': tool['description']} if tool.get('description') else {})})
        agents.extend(_agent(folder, manifest, relative) for relative in spec.get('agents', []))
    return {**data, 'tools': tools, 'agents': agents}


def base_url(service: str) -> str:
    entry = services().get(service)
    if not entry:
        raise ValueError(f'Plugin service is not enabled: {service}')
    value = os.getenv(entry['url_env'], '').strip().rstrip('/')
    if not value:
        raise ValueError(f'Service endpoint is not configured for {service} ({entry["url_env"]})')
    return value


def auth_headers(service: str) -> dict:
    entry = services().get(service) or {}
    token_env = entry.get('token_env')
    token = os.getenv(token_env, '').strip() if token_env else ''
    return {'Authorization': 'Bearer ' + token} if token else {}
