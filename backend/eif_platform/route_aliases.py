"""Noun aliases for action routes that end in a verb.

`POST .../publish` is also served at `POST .../publications`, `.../approve` at
`.../approvals` and so on. The alias is rewritten to the original path before
routing, so authorization, confirmation, idempotency and timeout budgets are
identical. OpenAPI lists the noun path as preferred and marks the verb path
deprecated; existing clients keep working.
"""
from __future__ import annotations

import copy
import re

VERB_NOUNS = {
    'publish': 'publications', 'approve': 'approvals', 'reject': 'rejections', 'upload': 'uploads',
    'validate': 'validations', 'validate-graph': 'graph-validations', 'cancel': 'cancellations',
    'submit': 'submissions', 'normalize': 'normalizations', 'transition': 'transitions',
    'inspect': 'inspections', 'evaluate': 'evaluations', 'execute': 'executions',
    'execute-preview': 'preview-executions', 'reconcile': 'reconciliations', 'reassess': 'reassessments',
    'resolve': 'resolutions', 'refresh': 'refreshes', 'export': 'exports', 'commit': 'commits',
    'retry-graph': 'graph-retries', 'generate': 'generations', 'compare': 'comparisons',
    'apply': 'applications', 'apply-automatic': 'automatic-applications', 'register': 'registrations',
    'renew': 'renewals', 'request': 'requests', 'preview': 'previews', 'check': 'checks',
    'boc-check': 'boc-checks', 'review': 'reviews', 'reason': 'reasoning-runs', 'run': 'runs',
    'replay': 'replays', 'transform': 'transformations', 'sync': 'synchronizations',
    'delete-data': 'data-deletions', 'reset-database': 'database-resets', 'reset-vanilla': 'vanilla-resets',
    'clean-schema': 'schema-cleanups', 'clear-import-workflows': 'import-workflow-clearances',
    'disable': 'disablements', 'merge': 'merges',
}
WRITE_METHODS = {'POST', 'PUT', 'PATCH', 'DELETE'}


def _pattern(path: str) -> re.Pattern:
    parts = re.split(r'(\{[^}]+\})', path)
    return re.compile('^' + ''.join('[^/]+' if p.startswith('{') else re.escape(p) for p in parts) + '$')


def alias_table(routes):
    """[(alias_regex, alias_path_format, original_path_format, methods)] excluding collisions."""
    from .openapi_contract import effective_routes
    real = {}
    for route in effective_routes(routes):  # included routers are lazy in newer FastAPI
        path = getattr(route, 'path_format', None) or getattr(route, 'path', None)
        if path:
            real.setdefault(path, set()).update(getattr(route, 'methods', None) or set())
    table = []
    for path, methods in real.items():
        head, _, last = path.rstrip('/').rpartition('/')
        noun = VERB_NOUNS.get(last)
        write = methods & WRITE_METHODS
        if not noun or not write:
            continue
        alias = f'{head}/{noun}'
        if real.get(alias, set()) & write:
            continue  # a real route already owns the noun path
        table.append((_pattern(alias), alias, path, write))
    return table


class RouteAliasMiddleware:
    def __init__(self, app, routes_provider):
        self.app, self.routes_provider, self.table = app, routes_provider, None

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'http' and scope.get('method') in WRITE_METHODS:
            if self.table is None:
                self.table = alias_table(self.routes_provider())
            path = scope.get('path', '')
            for regex, alias, original, methods in self.table:
                if scope['method'] in methods and regex.match(path):
                    verb = original.rstrip('/').rpartition('/')[2]
                    rewritten = path.rstrip('/').rpartition('/')[0] + '/' + verb
                    scope = {**scope, 'path': rewritten, 'raw_path': rewritten.encode('utf-8'),
                             'eif_alias_of': path}
                    break
        await self.app(scope, receive, send)


def describe_aliases(document: dict, routes) -> dict:
    paths = document.get('paths', {})
    for _, alias, original, methods in alias_table(routes):
        item = paths.get(original)
        if not item:
            continue
        target = paths.setdefault(alias, {})
        for method in methods:
            operation = item.get(method.lower())
            if not operation or method.lower() in target:
                continue
            copy_op = copy.deepcopy(operation)
            if copy_op.get('operationId'):
                copy_op['operationId'] += '_resource'
            copy_op['x-eif-replaces'] = original
            target[method.lower()] = copy_op
            operation['deprecated'] = True
            operation['x-eif-preferred-path'] = alias
    return document
