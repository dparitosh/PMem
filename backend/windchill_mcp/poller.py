"""Runs the Windchill -> EIF event submit on an interval.

Until the Windchill MCP server publishes a change-list tool, the change numbers come from a text file
(one change number per line, `#` starts a comment). Run once with `--once`, or leave it running.

Configuration is read from environment variables. Values are never logged; only names of missing variables are.
"""
from __future__ import annotations

import argparse
import asyncio
import ipaddress
import logging
import os
import socket
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Awaitable, Callable, Mapping
from urllib.parse import urlparse

import httpx

from . import client, contract, event_sync

log = logging.getLogger('eif.windchill_poller')

# Outcomes that need no retry: the event exists in EIF (or conflicts with an existing one).
DONE_OUTCOMES = {'accepted', 'idempotent', 'conflict'}
MIN_INTERVAL_SECONDS = 10.0


class SettingsError(RuntimeError):
    """Configuration is missing or invalid. The message names variables, never their values."""


@dataclass(frozen=True)
class Settings:
    mcp_url: str
    apim_key: str
    data_base: str
    source_id: str
    event_token: str
    numbers_file: Path
    interval_seconds: float
    question: str = event_sync.DEFAULT_QUESTION
    allow_internal_http: bool = False

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> 'Settings':
        if env.get('WINDCHILL_MCP_ENABLED', '').strip().lower() != 'true':
            raise SettingsError('WINDCHILL_MCP_ENABLED is not true; the poller is off.')
        required = ['WINDCHILL_MCP_URL', 'EIF_PLM_SOURCE_ID', 'SPEED_EVENT_TOKEN',
                    'WINDCHILL_MCP_CHANGE_NUMBERS_FILE']
        missing = [name for name in required if not env.get(name, '').strip()]
        if missing:
            raise SettingsError('Missing configuration: ' + ', '.join(missing))
        try:
            interval = float(env.get('WINDCHILL_MCP_POLL_SECONDS', '120'))
        except ValueError as exc:
            raise SettingsError('WINDCHILL_MCP_POLL_SECONDS is not a number.') from exc
        if interval < MIN_INTERVAL_SECONDS:
            raise SettingsError(f'WINDCHILL_MCP_POLL_SECONDS must be at least {MIN_INTERVAL_SECONDS:g}.')
        mcp_url = env['WINDCHILL_MCP_URL'].strip()
        data_base = env.get('EIF_PLM_DATA_BASE', 'http://127.0.0.1:8019').strip()
        allow_internal_http = env.get('ALLOW_INSECURE_INTERNAL_HTTP', '').strip().lower() == 'true'
        _require_secure_url('WINDCHILL_MCP_URL', mcp_url, allow_internal_http)
        _require_secure_url('EIF_PLM_DATA_BASE', data_base, allow_internal_http)
        if allow_internal_http and (mcp_url.startswith('http://') or data_base.startswith('http://')):
            log.warning('Plain HTTP is enabled for a private address. Credentials are not encrypted in transit; use only on a trusted internal network.')
        return cls(
            mcp_url=mcp_url,
            apim_key=env.get('WINDCHILL_MCP_APIM_KEY', '').strip(),
            data_base=data_base,
            source_id=env['EIF_PLM_SOURCE_ID'].strip(),
            event_token=env['SPEED_EVENT_TOKEN'].strip(),
            numbers_file=Path(env['WINDCHILL_MCP_CHANGE_NUMBERS_FILE'].strip()),
            interval_seconds=interval,
            question=env.get('EIF_PLM_DECISION_QUESTION', '').strip() or event_sync.DEFAULT_QUESTION,
            allow_internal_http=allow_internal_http,
        )

    def mcp_headers(self, person_token: str) -> dict[str, str]:
        """Bearer credential for Windchill, plus the APIM key only when one is configured."""
        headers = {'Authorization': f'Bearer {person_token}'} if person_token else {}
        if self.apim_key:
            headers['Ocp-Apim-Subscription-Key'] = self.apim_key
        return headers


# Returns a bearer token for the person on whose behalf a run is made (OAuth on-behalf-of, see WINDCHILL_MCP_INTEGRATION.md 3).
TokenProvider = Callable[[], Awaitable[str]]


LOOPBACK_HOSTS = {'127.0.0.1', 'localhost', '::1'}


def _is_private_address(host: str | None) -> bool:
    """True when the host is a private IP literal, or a name whose every resolved address is private.

    A name that does not resolve, or that resolves to any public address, is refused.
    The check runs when settings load, so a later DNS change is not seen until the next start.
    """
    if not host:
        return False
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    addresses = {info[4][0].split('%', 1)[0] for info in infos}
    try:
        return bool(addresses) and all(ipaddress.ip_address(address).is_private for address in addresses)
    except ValueError:
        return False


def _require_secure_url(name: str, value: str, allow_internal_http: bool = False) -> None:
    """Credentials travel in these requests. Plain http is allowed for loopback, or for a private IP when explicitly enabled."""
    parsed = urlparse(value)
    if parsed.scheme == 'https' and parsed.hostname:
        return
    if parsed.scheme == 'http' and parsed.hostname in LOOPBACK_HOSTS:
        return
    if parsed.scheme == 'http' and allow_internal_http and _is_private_address(parsed.hostname):
        return
    raise SettingsError(f'{name} must use https. Plain http is allowed only for loopback, or for a private IP when ALLOW_INSECURE_INTERNAL_HTTP=true.')


def read_change_numbers(path: Path) -> list[str]:
    """Valid, unique change numbers from the file. Invalid lines are skipped and counted, not echoed."""
    numbers: list[str] = []
    invalid = 0
    for raw in path.read_text(encoding='utf-8').splitlines():
        text = raw.strip()
        if not text or text.startswith('#'):
            continue
        if contract.NUMBER.match(text):
            numbers.append(text)
        else:
            invalid += 1
    if invalid:
        log.warning('Skipped %d invalid change number line(s) in the change number file.', invalid)
    return list(dict.fromkeys(numbers))


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


async def poll_cycle(settings: Settings, done: set[str], *, token_provider: TokenProvider,
                     occurred_at: Callable[[], str] = utc_now_iso,
                     mcp_transport: httpx.AsyncBaseTransport | None = None,
                     event_transport: httpx.AsyncBaseTransport | None = None) -> list[event_sync.SubmitResult]:
    """One pass: submit every change number not yet done. `done` is updated in place."""
    numbers = [number for number in read_change_numbers(settings.numbers_file) if number not in done]
    if not numbers:
        return []
    person_token = await token_provider()
    results = await event_sync.submit_changes(
        numbers, mcp_url=settings.mcp_url, mcp_headers=settings.mcp_headers(person_token), data_base=settings.data_base,
        source_id=settings.source_id, event_token=settings.event_token, occurred_at=occurred_at(),
        question=settings.question, mcp_transport=mcp_transport, event_transport=event_transport)
    for result in results:
        if result.outcome in DONE_OUTCOMES:
            done.add(result.change_number)
    log.info('Poll cycle: %s', dict(Counter(result.outcome for result in results)))
    return results


async def run(settings: Settings, *, token_provider: TokenProvider, cycles: int | None = None,
              sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
    """Run poll cycles every `interval_seconds`. `cycles=None` runs until stopped."""
    done: set[str] = set()
    completed = 0
    while cycles is None or completed < cycles:
        try:
            await poll_cycle(settings, done, token_provider=token_provider)
        except OSError as exc:
            log.error('Poll cycle could not read the change number file: %s', type(exc).__name__)
        except (ValueError, client.WindchillMCPError, httpx.HTTPError) as exc:
            # Bad bytes in the number file, or a response that is not usable. Log the type only and keep polling.
            log.error('Poll cycle failed and will retry: %s', type(exc).__name__)
        completed += 1
        if cycles is None or completed < cycles:
            await sleep(settings.interval_seconds)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Submit Windchill changes to EIF as PLM events.')
    parser.add_argument('--once', action='store_true', help='run one cycle and exit')
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s %(message)s')
    try:
        settings = Settings.from_env()
    except SettingsError as exc:
        log.error('%s', exc)
        return 2
    try:
        token_provider = build_token_provider()
    except SettingsError as exc:
        log.error('%s', exc)
        return 2
    if token_provider is None:
        log.error('No Windchill credential is configured. Set WINDCHILL_MCP_SERVICE_TOKEN in the environment. Nothing was sent.')
        return 2
    asyncio.run(run(settings, token_provider=token_provider, cycles=1 if args.once else None))
    return 0


def build_token_provider(env: Mapping[str, str] = os.environ) -> TokenProvider | None:
    """A service credential for Windchill, read from WINDCHILL_MCP_SERVICE_TOKEN. None means the poller refuses to run.

    Windchill applies this account's rights to every event, so per-person attribution is not recorded.
    """
    mode = env.get('WINDCHILL_MCP_AUTH', 'service-token').strip().lower()
    if mode == 'mcp-managed':
        # The MCP server authenticates to Windchill itself; EIF sends no Windchill credential.
        # Without this explicit acknowledgement, a mistyped or copied setting would silently drop authentication.
        if env.get('WINDCHILL_MCP_AUTH_ACKNOWLEDGED', '').strip() != 'true':
            raise SettingsError('WINDCHILL_MCP_AUTH=mcp-managed requires WINDCHILL_MCP_AUTH_ACKNOWLEDGED=true: the MCP server must enforce Windchill authentication.')

        async def managed() -> str:
            return ''
        return managed
    if mode != 'service-token':
        raise SettingsError('WINDCHILL_MCP_AUTH must be service-token or mcp-managed.')
    token = env.get('WINDCHILL_MCP_SERVICE_TOKEN', '').strip()
    if not token:
        return None

    async def provider() -> str:
        return token
    return provider


if __name__ == '__main__':
    raise SystemExit(main())
