"""Normalize FastAPI's JSON Schema output for the published OAS 3.0 contract."""
from copy import deepcopy
import inspect
import ast
import textwrap


def normalize_openapi(document: dict) -> dict:
    result = deepcopy(document)
    schemas = result.get('components', {}).get('schemas', {})

    def convert(value):
        if isinstance(value, list):
            return [convert(item) for item in value]
        if not isinstance(value, dict):
            return value
        value = {key: ({name: convert(schema) for name, schema in item.items()}
                       if key in {'properties', 'schemas'} and isinstance(item, dict) else
                       convert(item)) if key not in {'example', 'default', 'enum', 'const'} else item
                 for key, item in value.items()}
        if 'const' in value:
            value['enum'] = [value.pop('const')]
        if 'examples' in value and isinstance(value['examples'], list):
            examples = value.pop('examples')
            if examples:
                value.setdefault('example', examples[0])
        for key, boundary in [('exclusiveMinimum', 'minimum'), ('exclusiveMaximum', 'maximum')]:
            if key in value and not isinstance(value[key], bool):
                value[boundary] = value[key]
                value[key] = True
        if value.get('type') == 'null':
            value.pop('type')
            value['enum'] = [None]
        # Null branches become typed nullable branches. Keep reference siblings
        # inside allOf because OAS 3.0 ignores siblings of a Reference Object.
        for union in ('anyOf', 'oneOf'):
            branches = value.get(union)
            if branches and any(branch == {'enum': [None]} for branch in branches):
                branches = [branch for branch in branches if branch != {'enum': [None]}]
                for branch in branches:
                    if '$ref' in branch:
                        target = schemas.get(branch['$ref'].rsplit('/', 1)[-1], {})
                        reference = branch.pop('$ref')
                        branch['allOf'] = [{'$ref': reference}]
                        branch['type'] = target.get('type', 'object')
                    branch['nullable'] = True
                if len(branches) == 1:
                    value.pop(union)
                    value = {**branches[0], **value}
                else:
                    value[union] = branches or [{'enum': [None]}]
        return value

    result = convert(result)
    result['openapi'] = '3.0.3'
    return result


def _authorization_details(endpoint, dependency_calls, *, method, path):
    """Describe credential names from authorization code, never environment values.

    Unknown/dynamic expressions stay unresolved rather than guessing a write key.
    """
    profiles = set()
    approval = False
    visited = set()
    def inspect_call(function):
        nonlocal approval
        name = getattr(function, '__name__', '')
        # These are terminal authorization primitives, not route helpers.
        # Following their implementations would mix Entra fallback branches
        # into operations that require only a service header.
        if name in {'approval_identity', 'service_write_identity', 'verify_key'}:
            return
        if name == 'graph_read_identity':
            profiles.add('GRAPH_READ_TOKEN')
            return
        if name == 'require_admin_api_key':
            profiles.add('ADMIN_API_KEY')
            return
        if name in {'_modeling_graph_identity', '_modeling_identity'}:
            profiles.add('GRAPH_READ_TOKEN' if method in {'GET', 'HEAD', 'OPTIONS'} else 'ONTOLOGY_APPROVAL_TOKEN')
            return
        if name == '_metadata_registry_identity':
            profiles.add('ADMIN_API_KEY' if path.endswith('/migrations/postgres') else
                         'GRAPH_READ_TOKEN' if method in {'GET','HEAD','OPTIONS'} else 'ONTOLOGY_APPROVAL_TOKEN')
            return
        if name in {'_qif_identity', '_ingestion_identity'}:
            if method in {'GET', 'HEAD', 'OPTIONS'}:
                return
            if name == '_ingestion_identity':
                profiles.add('INGESTION_WRITE_TOKEN')
                return
        if not callable(function) or id(function) in visited or len(visited) >= 32:
            return
        visited.add(id(function))
        try:
            tree = ast.parse(textwrap.dedent(inspect.getsource(function)))
        except (TypeError, OSError, SyntaxError):
            return
        namespace = getattr(function, '__globals__', {})
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                continue
            if node.func.id == 'verify_key' and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                profiles.add(node.args[0].value)
            if node.func.id in {'approval_identity', 'service_write_identity'}:
                approval = approval or node.func.id == 'approval_identity'
                for keyword in node.keywords:
                    if keyword.arg == 'token_env' and isinstance(keyword.value, ast.Constant) and isinstance(keyword.value.value, str):
                        profiles.add(keyword.value.value)
            helper = namespace.get(node.func.id)
            if callable(helper) and str(getattr(helper, '__module__', '')).startswith('backend.'):
                inspect_call(helper)
    inspect_call(endpoint)
    for function in dependency_calls:
        inspect_call(function)
    return sorted(profiles), approval


def credential_profiles(endpoint, dependency_calls, *, method, path):
    return _authorization_details(endpoint, dependency_calls, method=method, path=path)[0]


def effective_routes(routes):
    """Visit concrete routes on both eager and lazy FastAPI router versions.

    Newer FastAPI retains included routers until route-context resolution.
    Their effective contexts carry the combined prefix and dependencies; using
    original_router.routes would lose that context and mislabel operations.
    """
    for route in routes:
        contexts = getattr(route, 'effective_route_contexts', None)
        if callable(contexts):
            yield from contexts()
        else:
            yield route


def describe_security(document, routes):
    schemes = document.setdefault('components', {}).setdefault('securitySchemes', {})
    schemes.update({'BearerKey': {'type': 'http', 'scheme': 'bearer', 'description': 'Runtime service API key or gateway bearer. Credential scopes differ by service and operation.'},
                    'ApiKey': {'type': 'apiKey', 'in': 'header', 'name': 'X-API-Key'}})
    for route in effective_routes(routes):
        path = getattr(route, 'path_format', None)
        if path not in document.get('paths', {}):
            continue
        try:
            source = inspect.getsource(route.endpoint)
        except (TypeError, OSError):
            source = ''
        dependency_names = set()
        dependency_calls = []
        def visit(dependant):
            for dependency in getattr(dependant, 'dependencies', []):
                dependency_names.add(getattr(dependency.call, '__name__', ''))
                dependency_calls.append(dependency.call)
                visit(dependency)
        visit(getattr(route, 'dependant', None))
        header_required = bool(dependency_names & {'graph_read_identity', '_qif_identity', '_ingestion_identity', '_modeling_identity', '_modeling_graph_identity', '_metadata_registry_identity'})
        header_required = header_required or 'graph_read_identity(' in source or 'service_write_identity(' in source
        for method in getattr(route, 'methods', []):
            operation = document['paths'][path].get(method.lower())
            if operation is None:
                continue
            profiles, approval = _authorization_details(route.endpoint, dependency_calls, method=method, path=path)
            # Public QIF/ingestion reads remain public; modeling reads require
            # graph-read identity. Body approval is a separate documented path.
            public_read = method in {'GET', 'HEAD'} and dependency_names and dependency_names <= {'_qif_identity', '_ingestion_identity'}
            if 'require_admin_api_key' in dependency_names:
                operation['security'] = [{'ApiKey': []}]
                operation.setdefault('responses', {}).setdefault('401', {'description': 'Invalid or missing administrator API key'})
            elif header_required and not public_read:
                operation['security'] = [{'BearerKey': []}, {'ApiKey': []}]
            elif approval and 'security' not in operation:
                # An explicit security declaration (for example openapi_extra) is kept as written.
                operation['security'] = [{'BearerKey': []}, {'ApiKey': []}, {}]
            if profiles and 'security' not in operation:
                operation['security'] = [{'ApiKey': []}] if profiles == ['ADMIN_API_KEY'] else [{'BearerKey': []}, {'ApiKey': []}]
            if profiles or approval or (header_required and not public_read):
                operation['x-eif-authorization'] = {'credential_profiles': profiles, 'resolution': 'explicit' if profiles else 'unresolved', 'approval_fields': ['approved_by', 'approval_token'] if approval else [],
                    'required_fields_in_token_mode': [], 'identity_source': 'verified-credential',
                    'note': 'Runtime authorization remains enforced. Approval requires the configured operation token or trusted gateway role; the global read key does not grant write permission.'}
                operation.setdefault('responses', {}).setdefault('403', {'description': 'Required identity, API key or approval is absent or invalid'})
    return document


def contract_errors(document):
    errors = []
    if not isinstance(document, dict):
        return ['OpenAPI document must be an object']
    operation_ids = set()
    if document.get('openapi') != '3.0.3':
        errors.append('Expected OpenAPI 3.0.3')
    def walk(value, location):
        if isinstance(value, dict):
            if value.get('type') == 'null':
                errors.append(f'{location}: null type is incompatible with OAS 3.0')
            if isinstance(value.get('type'), list):
                errors.append(f'{location}: type arrays are incompatible with OAS 3.0')
            for key, item in value.items():
                if key not in {'example', 'default', 'enum'}:
                    walk(item, location + '/' + key)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, f'{location}/{index}')
    walk(document.get('components', {}).get('schemas', {}), 'schemas')
    def validate_body_schema(schema, location, visited=None):
        if not isinstance(schema, dict):
            errors.append(f'{location}: request body schema must be an object')
            return
        visited = set(visited or ())
        reference = schema.get('$ref')
        if reference:
            if reference in visited:
                return
            visited.add(reference)
            if not reference.startswith('#/components/schemas/'):
                errors.append(f'{location}: request body uses an unsupported schema reference')
                return
            name = reference.rsplit('/', 1)[-1].replace('~1', '/').replace('~0', '~')
            target = document.get('components', {}).get('schemas', {}).get(name)
            if target is None:
                errors.append(f'{location}: request body schema reference is missing')
                return
            validate_body_schema(target, location, visited)
            return
        composed = False
        for union in ('anyOf', 'oneOf', 'allOf'):
            for branch in schema.get(union, []):
                composed = True
                validate_body_schema(branch, location, visited)
        # Nullable OAS 3.0 reference wrappers inherit their fields from allOf.
        # Their branches were checked above; an empty referenced object still fails.
        if schema.get('type') == 'object' and not schema.get('properties') and not schema.get('x-eif-dynamic-body') and not composed:
            errors.append(f'{location}: JSON object request body needs named fields or an explicit dynamic-body contract')

    for path, operations in document.get('paths', {}).items():
        for method, operation in operations.items():
            if method not in {'get', 'post', 'put', 'patch', 'delete', 'head', 'options', 'trace'}:
                continue
            walk(operation, path + '/' + method)
            request_body = operation.get('requestBody', {})
            if isinstance(request_body, dict):
                for media_type, content in request_body.get('content', {}).items():
                    if media_type == 'application/json' or media_type.endswith('+json'):
                        validate_body_schema(content.get('schema', {}), path + '/' + method + '/requestBody')
            identity = operation.get('operationId')
            if not identity or identity in operation_ids:
                errors.append(f'{path}/{method}: missing or duplicate operationId')
            operation_ids.add(identity)
    return errors


if __name__ == '__main__':
    import json
    import sys
    errors = contract_errors(json.loads(sys.stdin.buffer.read().decode('utf-8-sig')))
    print(json.dumps({'valid': not errors, 'errors': errors}))
    sys.exit(1 if errors else 0)


PROBLEM_SCHEMA = {
    'type': 'object', 'required': ['type', 'title', 'status', 'code', 'detail', 'retryable'],
    'description': 'RFC 9457 problem details. Branch on `code`; retry only when `retryable` is true; '
                   'fix the listed `errors` fields before resubmitting; quote `request_id` when reporting.',
    'properties': {
        'type': {'type': 'string'}, 'title': {'type': 'string'}, 'status': {'type': 'integer'},
        'code': {'type': 'string', 'example': 'VALIDATION_ERROR'},
        'detail': {'description': 'Human-readable explanation (string, or the former validation list).'},
        'retryable': {'type': 'boolean'}, 'request_id': {'type': 'string', 'nullable': True},
        'instance': {'type': 'string'},
        'errors': {'type': 'array', 'items': {'type': 'object', 'properties': {
            'field': {'type': 'string'}, 'reason': {'type': 'string'}, 'type': {'type': 'string'}}}},
    },
}
IDEMPOTENCY_PARAMETER = {
    'name': 'Idempotency-Key', 'in': 'header', 'required': False,
    'schema': {'type': 'string', 'pattern': '^[A-Za-z0-9._:-]{8,128}$'},
    'description': 'Recommended for agents and any client that retries. Reusing the key with the same body '
                   'returns the original response (header Idempotent-Replayed: true) instead of acting twice; '
                   'reusing it with a different body returns 422 IDEMPOTENCY_KEY_REUSED.',
}
STANDARD_ERRORS = {'400': 'Malformed request or invalid Idempotency-Key', '401': 'Credential missing',
                   '403': 'Credential lacks the required scope', '404': 'Resource not found',
                   '409': 'Conflicts with current state, or the same Idempotency-Key is still running',
                   '422': 'Validation failed; see errors[]', '429': 'Rate limited; honour Retry-After',
                   '503': 'Dependency unavailable; retryable'}


DESTRUCTIVE_SEGMENTS = {'reset-database', 'delete-data', 'clean-schema', 'reset-vanilla', 'clear-import-workflows',
                        'database-resets', 'data-deletions', 'schema-cleanups', 'vanilla-resets', 'import-workflow-clearances'}
HIGH_RISK_SEGMENTS = {'publish', 'publications', 'approve', 'approvals', 'apply', 'applications', 'apply-automatic',
                      'automatic-applications', 'execute', 'executions', 'commit', 'commits', 'transition', 'transitions',
                      'releases', 'change', 'decision', 'reject', 'rejections', 'submit', 'submissions'}


def operation_risk(method: str, path: str) -> str:
    segments = set(path.strip('/').split('/'))
    if method == 'get':
        return 'read'
    if method == 'delete' or segments & DESTRUCTIVE_SEGMENTS:
        return 'destructive'
    if segments & HIGH_RISK_SEGMENTS:
        return 'high'
    return 'write'


def generated_description(method: str, path: str, operation: dict, risk: str) -> str:
    summary = (operation.get('summary') or path).rstrip('.')
    resource = ' '.join(s for s in path.strip('/').split('/') if s not in {'api', 'v1'} and not s.startswith('{')) or path
    params = [p.get('name') for p in operation.get('parameters', []) if isinstance(p, dict) and p.get('in') == 'path']
    profiles = (operation.get('x-eif-authorization') or {}).get('credential_profiles') or []
    lines = [f"{summary}."]
    lines.append({'read': f"Reads {resource}; does not change data.",
                  'write': f"Changes {resource}.",
                  'high': f"Changes governed state ({resource}); call only when the user asked for this action.",
                  'destructive': f"DESTRUCTIVE ({resource}): requires a person; agent-initiated calls are refused."}[risk])
    if params:
        lines.append('Path parameters: ' + ', '.join(params) + ' (use ids returned by list/read operations; never guess).')
    if profiles:
        lines.append('Credential profile: ' + ', '.join(profiles) + '.')
    if method != 'get':
        lines.append('Send an Idempotency-Key header so a retry after a timeout does not act twice.')
    else:
        lines.append('Large results: add eif_limit, eif_cursor and eif_fields to page and trim the response.')
    lines.append('Errors are problem+json: branch on `code`, retry only when `retryable` is true.')
    return ' '.join(lines)


def describe_agent_contract(document: dict) -> dict:
    """Document the shared error contract, Idempotency-Key, paging and risk on every operation."""
    from .response_shaping import OPENAPI_PARAMETERS
    schemas = document.setdefault('components', {}).setdefault('schemas', {})
    schemas['Problem'] = PROBLEM_SCHEMA
    ref = {'$ref': '#/components/schemas/Problem'}
    for path, item in document.get('paths', {}).items():
        for method, operation in item.items():
            if method not in {'get', 'post', 'put', 'patch', 'delete'} or not isinstance(operation, dict):
                continue
            responses = operation.setdefault('responses', {})
            for status, text in STANDARD_ERRORS.items():
                if status == '422' and '422' in responses:
                    responses['422'] = {'description': text, 'content': {'application/problem+json': {'schema': ref}}}
                    continue
                responses.setdefault(status, {'description': text, 'content': {'application/problem+json': {'schema': ref}}})
            risk = operation_risk(method, path)
            operation['x-eif-mutates'] = method != 'get'
            operation['x-eif-risk'] = risk
            if len((operation.get('description') or '').strip()) < 20:
                operation['description'] = generated_description(method, path, operation, risk)
                operation['x-eif-description-source'] = 'generated'
            if method == 'get' and not path.rstrip('/').endswith('}'):
                params = operation.setdefault('parameters', [])
                names = {p.get('name') for p in params if isinstance(p, dict)}
                params.extend(dict(p) for p in OPENAPI_PARAMETERS if p['name'] not in names)
            if method != 'get':
                params = operation.setdefault('parameters', [])
                if not any(isinstance(p, dict) and p.get('name', '').lower() == 'idempotency-key' for p in params):
                    params.append(dict(IDEMPOTENCY_PARAMETER))
                operation['x-eif-idempotency'] = 'Idempotency-Key header'
    return document
