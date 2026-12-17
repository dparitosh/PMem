"""Validated service URL lookup shared by cross-service clients."""
from __future__ import annotations
import os
from urllib.parse import urlsplit, unquote

def service_url(name: str, local_default: str) -> str:
    value = os.getenv(name, '').strip()
    if not value:
        production = any(os.getenv(key, '').strip().lower() in {'prod', 'production'}
                         for key in ('EIF_ENV', 'ENVIRONMENT', 'APP_ENV', 'DEPLOYMENT_ENV'))
        if production or os.getenv('EIF_ROUTING_MODE', '').strip().lower() == 'gateway':
            raise RuntimeError(f'{name} must be configured for production or gateway routing')
        value = local_default
    try:
        parsed = urlsplit(value)
        port = parsed.port
        path = unquote(parsed.path)
        valid = (parsed.scheme in {'http', 'https'} and parsed.hostname
                 and (port is None or port > 0)
                 and not parsed.username and not parsed.password
                 and not parsed.query and not parsed.fragment
                 and not any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value + path)
                 and not any(c in value for c in '<>{}*\\')
                 and not any(part in {'.', '..'} for part in path.split('/')))
    except ValueError:
        valid = False
    if not valid:
        raise RuntimeError(f'{name} must be an HTTP/HTTPS service URL without credentials, placeholders or query strings')
    return value.rstrip('/')


# Port offsets from EIF_LOCAL_SERVICE_BASE_PORT (default 8010); the same order as deploy/infra/deployment/services.json.
SERVICE_OFFSETS = {'ontology': 1, 'agentic': 2, 'oslc': 5, 'data-pipeline': 9}
_WILDCARD = {'', '0.0.0.0', '::', '*'}


def _base_port(env) -> int:
    raw = str(env.get('EIF_LOCAL_SERVICE_BASE_PORT', '') or '').strip()
    return int(raw) if raw.isdigit() and 1024 <= int(raw) <= 65520 else 8010


def _url_host(host: str) -> str:
    return f'[{host}]' if ':' in host and not host.startswith('[') else host


def peer_host(env=None) -> str:
    """Address one EIF service uses to call another: the address the services listen on (EIF_SERVICE_HOST)."""
    env = os.environ if env is None else env
    host = str(env.get('EIF_SERVICE_HOST', '') or '').strip()
    return '127.0.0.1' if host in _WILDCARD else host


def own_service_url(service: str, env=None) -> str:
    """Default address of one EIF service, derived from EIF_SERVICE_HOST and the base port.

    Settings such as EIF_PLM_DATA_BASE only need a value when the service really runs elsewhere."""
    env = os.environ if env is None else env
    return f'http://{_url_host(peer_host(env))}:{_base_port(env) + SERVICE_OFFSETS[service]}'


def is_own_service(url: str, env=None) -> bool:
    """True when the URL is an EIF service on the address the services listen on."""
    try:
        parsed = urlsplit(url)
        return bool(parsed.hostname) and parsed.hostname == peer_host(os.environ if env is None else env).strip('[]')
    except ValueError:
        return False


def public_service_url(service: str, env=None) -> str:
    """Address other computers use for an EIF service: EIF_LOCAL_SERVICE_HOST, else the listening address."""
    env = os.environ if env is None else env
    host = str(env.get('EIF_LOCAL_SERVICE_HOST', '') or '').strip() or peer_host(env)
    return f'http://{_url_host(host)}:{_base_port(env) + SERVICE_OFFSETS[service]}'
