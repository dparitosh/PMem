"""Entry-point registration contract for hosts: register_tool(id, callable).

Read tools only. Rule proposal and approval stay human actions in the viewer.
"""
import os

import httpx

TOOLS = {
    'coem.model': ('GET', '/api/model'),
    'coem.assess': ('POST', '/api/assess'),
    'coem.rules': ('GET', '/api/rules'),
}


def invoke(tool, payload):
    if tool not in TOOLS:
        raise ValueError('Unknown OEM NPI tool')
    method, path = TOOLS[tool]
    base = os.environ['COEM_VIEWER_URL'].rstrip('/')
    response = httpx.request(method, base + path, **({'json': payload} if method == 'POST' else {}),
                             timeout=60, follow_redirects=False, trust_env=False)
    response.raise_for_status()
    return response.json()


def register(registry):
    from functools import partial
    for tool in TOOLS:
        registry.register_tool(tool, partial(invoke, tool))
