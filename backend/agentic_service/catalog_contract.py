"""Reject ambiguous agent identities and broken execution references at load time."""
import re
SERVICES = {'agentic', 'ontology', 'graph', 'ingestion', 'oslc', 'qif', 'catalog', 'data_products', 'ceim', 'data_pipeline'}


def _plugin_services():
    from .plugin_catalog import services
    return set(services())


def validate_catalog(data):
    if not isinstance(data, dict):
        raise ValueError('Catalog must be an object')
    groups = {}
    for kind in ('agents', 'tools', 'mcp_servers', 'workflows'):
        values = data.get(kind)
        if not isinstance(values, list):
            raise ValueError(f'Catalog {kind} must be a list')
        identities = {}
        for value in values:
            if not isinstance(value, dict) or not isinstance(value.get('id'), str) or not value['id'].strip():
                raise ValueError(f'Catalog {kind} entries need non-empty string identities')
            if value['id'] in identities:
                raise ValueError(f'Duplicate {kind} identity: {value["id"]}')
            identities[value['id']] = value
        groups[kind] = identities
    for server in groups['mcp_servers'].values():
        _validate_mcp_server(server)
    for tool in groups['tools'].values():
        if type(tool.get('mutates')) is not bool:
            raise ValueError(f'Tool mutates must be a boolean: {tool["id"]}')
        if tool.get('transport') == 'openapi':
            if tool.get('service') not in SERVICES | _plugin_services() or tool.get('method') not in {'GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS'}:
                raise ValueError(f'Invalid HTTP tool: {tool["id"]}')
            if not isinstance(tool.get('path'), str) or not tool['path'].startswith('/'):
                raise ValueError(f'Invalid tool path: {tool["id"]}')
        elif tool.get('transport') == 'mcp':
            server = tool.get('server_id')
            if not isinstance(server, str) or server not in groups['mcp_servers']:
                raise ValueError(f'Invalid MCP server reference: {tool["id"]}')
            name = tool.get('name')
            if not isinstance(name, str) or not name.strip() or '\0' in name:
                raise ValueError(f'MCP tool requires a native name: {tool["id"]}')
        else:
            raise ValueError(f'Unsupported tool transport: {tool["id"]}')
    for agent in groups['agents'].values():
        if 'approval_required' in agent and type(agent['approval_required']) is not bool:
            raise ValueError(f'Agent approval_required must be a boolean: {agent["id"]}')
        prompt = agent.get('system_prompt')
        if prompt is not None and (not isinstance(prompt, str) or not prompt.strip() or len(prompt.encode('utf-8')) > 16384):
            raise ValueError(f'Invalid system prompt: {agent["id"]}')
        allowed = agent.get('tools')
        if not isinstance(allowed, list) or any(not isinstance(t, str) or t not in groups['tools'] for t in allowed):
            raise ValueError(f'Agent references invalid tools: {agent["id"]}')
        if len(allowed) != len(set(allowed)):
            raise ValueError(f'Agent has duplicate tools: {agent["id"]}')
        handoffs = agent.get('can_handoff_to', [])
        if not isinstance(handoffs, list) or any(not isinstance(t, str) or t not in groups['agents'] or t == agent['id'] for t in handoffs) \
                or len(handoffs) != len(set(handoffs)):
            raise ValueError(f'Agent has invalid handoffs: {agent["id"]}')
        if 'tag' in agent and (not isinstance(agent['tag'], str) or not agent['tag'].strip()):
            raise ValueError(f'Agent tag must be a non-empty string: {agent["id"]}')
    for workflow in groups['workflows'].values():
        governance = workflow.get('governance')
        if governance is not None:
            validate_procedure_governance(governance)
        steps = workflow.get('steps')
        if not isinstance(steps, list) or not steps:
            raise ValueError(f'Workflow requires steps: {workflow["id"]}')
        for step in steps:
            if not isinstance(step, dict) or not isinstance(step.get('agent_id'), str) or not isinstance(step.get('tool_id'), str):
                raise ValueError(f'Workflow has invalid step identities: {workflow["id"]}')
            if 'approval_required' in step and type(step['approval_required']) is not bool:
                raise ValueError(f'Workflow step approval_required must be a boolean: {workflow["id"]}')
            agent = groups['agents'].get(step['agent_id'])
            if agent is None or step.get('tool_id') not in agent['tools']:
                raise ValueError(f'Workflow has an invalid agent/tool binding: {workflow["id"]}')
    return data


def _validate_mcp_server(server):
    server_id = server['id']
    if server.get('transport') != 'stdio':
        raise ValueError(f'Unsupported MCP server transport: {server_id}. Configure stdio.')
    command = server.get('command')
    if not isinstance(command, str) or not command.strip() or '\0' in command:
        raise ValueError(f'MCP stdio server requires a command: {server_id}')
    args = server.get('args', [])
    if not isinstance(args, list) or any(not isinstance(arg, str) or '\0' in arg for arg in args):
        raise ValueError(f'MCP stdio args must be a list of strings: {server_id}')
    environment = server.get('environment', [])
    if not isinstance(environment, list) or any(
        not isinstance(key, str) or not key.strip() or '=' in key or '\0' in key
        for key in environment
    ):
        raise ValueError(f'MCP stdio environment must list variable names: {server_id}')


def validate_procedure_governance(governance):
    if not isinstance(governance, dict):
        raise ValueError('Workflow governance must be an object')
    if governance.get('status') not in {'proposed', 'approved', 'retired'}:
        raise ValueError('Invalid workflow governance status')
    if not re.fullmatch(r'\d+\.\d+\.\d+', str(governance.get('version', ''))):
        raise ValueError('Workflow governance requires a version')
    if governance['status'] == 'approved':
        if not isinstance(governance.get('approved_by'), str) or not governance['approved_by'].strip():
            raise ValueError('Approved procedure requires a deployment-review identity')
        if not re.fullmatch(r'[0-9a-f]{64}', str(governance.get('evaluation_sha256', ''))):
            raise ValueError('Approved procedure requires an evaluation artifact digest')
