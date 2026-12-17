"""Write EIF's registered agents as IIF agent YAML (name, description, system_prompt, tools, can_handoff_to, tag).

EIF stays the one source: edit the EIF catalog or config/agent-handoffs.json, then export again. Nothing is written
into IIF; copy the output with eif_dt_install.ps1 after review. EIF's controls IIF has no field for are kept in a
comment at the top of each file: approval_required, the EIF tools the agent may call and which of them change data.
Agents with an IIF tool wrapper in this pack list it under tools; the rest list none until a wrapper exists, so an
exported agent can never call more than EIF allows.

  backend\\.dt_venv\\Scripts\\python.exe deploy\\integrations\\iif\\export_agents.py --output release-dist\\iif-agents
"""
import argparse
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

ORCHESTRATION_AGENT = 'orchestration_Agent'   # IIF's own orchestrator, which may route to any agent
# EIF agent id -> IIF tool already shipped in this pack (AgentsRegistry/AgentTools).
IIF_TOOLS = {
    'graph-analyst': [('AgentsRegistry.AgentTools.eif_dt_graph_tools', 'eif_dt_graph_tool')],
    'ceim-mapper': [('AgentsRegistry.AgentTools.eif_dt_service_read_tools', 'ceim_contract_tool')],
    'data-product-governor': [('AgentsRegistry.AgentTools.eif_dt_service_read_tools', 'catalog_products_tool'),
                              ('AgentsRegistry.AgentTools.eif_dt_service_read_tools', 'catalog_product_tool')],
}


def file_stem(agent_id):
    return 'eif_' + re.sub(r'[^a-z0-9]+', '_', agent_id.lower()).strip('_')


def document(agent, names, mutating):
    from backend.agentic_service.agent_usage import PURPOSES
    handoffs = [names[target] for target in agent.get('can_handoff_to', [])] + [ORCHESTRATION_AGENT]
    body = {'name': names[agent['id']],
            'description': agent.get('description') or PURPOSES.get(agent['id'], agent['name']),
            'system_prompt': agent.get('system_prompt') or PURPOSES.get(agent['id'], agent['name']),
            'tools': [{'type': 'python', 'module': module, 'object': obj} for module, obj in IIF_TOOLS.get(agent['id'], [])],
            'can_handoff_to': list(dict.fromkeys(handoffs)),
            'tag': agent.get('tag', 'EIF')}
    changing = [tool for tool in agent['tools'] if tool in mutating]
    header = (f"# Exported from EIF agent '{agent['id']}'. Edit it in EIF and export again.\n"
              f"# approval_required: {str(bool(agent.get('approval_required'))).lower()}\n"
              f"# EIF tools: {', '.join(agent['tools'])}\n"
              f"# EIF tools that change data (need EIF approval; IIF holds no write token): {', '.join(changing) or 'none'}\n")
    return header + yaml.safe_dump(body, sort_keys=False, allow_unicode=True, width=110)


def export(output, catalog=None):
    from backend.agentic_service.catalog_loader import load_catalog
    catalog = catalog or load_catalog()
    names = {agent['id']: 'EIF ' + agent['name'] for agent in catalog['agents']}
    mutating = {tool['id'] for tool in catalog['tools'] if tool.get('mutates')}
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    written = []
    for agent in catalog['agents']:
        path = output / f"{file_stem(agent['id'])}.yaml"
        path.write_text(document(agent, names, mutating), encoding='utf-8')
        written.append(path)
    return written


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--output', default=str(ROOT / 'release-dist' / 'iif-agents'))
    files = export(parser.parse_args().output)
    print(f'Wrote {len(files)} IIF agent files to {Path(files[0]).parent if files else "-"}')
