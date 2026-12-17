"""Agentic control in the IIF form: tags and handoffs from config/agent-handoffs.json.

Each orchestrator lists the agents it may hand work to (can_handoff_to); each of those may hand back to the
orchestrators that delegate to it. Handoffs change who may receive work, never what that agent may do:
approval_required and mutating tools still apply to the receiving agent.
"""
import json
import os
from copy import deepcopy
from pathlib import Path

DEFAULT = Path(__file__).resolve().parents[2] / 'config' / 'agent-handoffs.json'


def load(path=None):
    selected = Path(path or os.getenv('AGENT_HANDOFFS_CONFIG') or DEFAULT)
    if not selected.is_file():
        return {'orchestrators': {}, 'tags': {}}
    data = json.loads(selected.read_text(encoding='utf-8'))
    if not isinstance(data.get('orchestrators', {}), dict) or not isinstance(data.get('tags', {}), dict):
        raise ValueError('Agent handoffs config needs "orchestrators" and "tags" objects')
    return data


def apply(source, config=None):
    config = load() if config is None else config
    catalog = deepcopy(source)
    agents = {agent['id']: agent for agent in catalog['agents']}
    handoffs = {identifier: [] for identifier in agents}
    for orchestrator, targets in (config.get('orchestrators') or {}).items():
        for name in [orchestrator, *targets]:
            if name not in agents:
                raise ValueError(f'Agent handoffs name an unknown agent: {name}')
        for target in targets:
            if target == orchestrator:
                raise ValueError(f'Agent cannot hand off to itself: {target}')
            handoffs[orchestrator].append(target)
            handoffs[target].append(orchestrator)
    tags = {}
    for tag, members in (config.get('tags') or {}).items():
        for member in members:
            if member not in agents:
                raise ValueError(f'Agent tag names an unknown agent: {member}')
            if member in tags:
                raise ValueError(f'Agent has two tags: {member}')
            tags[member] = tag
    for identifier, agent in agents.items():
        agent.setdefault('can_handoff_to', list(dict.fromkeys(handoffs[identifier])))
        if identifier in tags:
            agent.setdefault('tag', tags[identifier])
    return catalog
