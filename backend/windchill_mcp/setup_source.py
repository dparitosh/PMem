"""Register and approve the PLM source that the Windchill poller records events under.

Run once per environment, after EIF is up:

    python -m backend.windchill_mcp.setup_source --owner "<identity of SPEED_EVENT_TOKEN>"

It calls the data pipeline (port 8019, or EIF_PLM_DATA_BASE):
  1. POST /api/v1/pipeline/speed/sources                  (create, draft, disabled)
     Bearer SPEED_PATH_APPROVAL_TOKEN
  2. POST /api/v1/pipeline/speed/sources/{id}/approve     (approved, enabled)
     Bearer SPEED_PATH_APPROVAL_TOKEN
  3. GET  /api/v1/pipeline/speed/sources                  (verify)
     Bearer GRAPH_READ_TOKEN (the server rejects the approval token on this call)

Credentials come from the environment and are never printed:
  SPEED_PATH_APPROVAL_TOKEN  approval token for creating and approving sources
  GRAPH_READ_TOKEN           read token for the final listing check
  EIF_PLM_DATA_BASE          data pipeline address (default: EIF_SERVICE_HOST, port 8019)

The owner must be the identity the event token resolves to. Otherwise recording an event returns 404.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from typing import Sequence

import httpx

from backend.eif_platform.service_urls import own_service_url

SOURCE_ID = re.compile(r'[a-z][a-z0-9-]{2,62}')
SOURCES_PATH = '/api/v1/pipeline/speed/sources'
DEFAULT_SOURCE_ID = 'windchill-changes'
DEFAULT_STANDARD = 'Windchill'


class SetupError(RuntimeError):
    """The source could not be registered or approved. The message contains no credential values."""


def _headers(token: str) -> dict[str, str]:
    return {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}


def register_source(*, base: str, token: str, read_token: str, source_id: str, owner: str,
                    standard: str = DEFAULT_STANDARD, transport: httpx.BaseTransport | None = None) -> dict:
    """Create (if missing), approve, and return the source as EIF lists it."""
    if not SOURCE_ID.fullmatch(source_id):
        raise SetupError('source_id must be lowercase letters, digits and hyphens, 3 to 63 characters, starting with a letter.')
    if not owner.strip():
        raise SetupError('owner is required: the identity behind SPEED_EVENT_TOKEN.')
    if not token:
        raise SetupError('SPEED_PATH_APPROVAL_TOKEN is not set.')
    if not read_token:
        raise SetupError('GRAPH_READ_TOKEN is not set.')

    base = base.rstrip('/')
    with httpx.Client(timeout=30, transport=transport) as http:
        body = {'source_id': source_id, 'allowed_standards': [standard], 'name': f'{standard} change feed',
                'owner': owner.strip(), 'max_lateness_seconds': 300, 'retraction_policy': 'review'}
        created = http.post(base + SOURCES_PATH, json=body, headers=_headers(token))
        if created.status_code == 409:
            pass  # Already registered: approve it below, which is safe to repeat.
        elif created.status_code != 201:
            raise SetupError(f'Creating the source failed: HTTP {created.status_code}.')

        approved = http.post(f'{base}{SOURCES_PATH}/{source_id}/approve', json={}, headers=_headers(token))
        if approved.status_code != 200:
            raise SetupError(f'Approving the source failed: HTTP {approved.status_code}.')

        listed = http.get(base + SOURCES_PATH, headers=_headers(read_token))
        if listed.status_code != 200:
            raise SetupError(f'Listing sources failed: HTTP {listed.status_code}.')
        try:
            sources_listed = listed.json().get('sources', [])
        except (ValueError, AttributeError) as exc:
            raise SetupError('Listing sources returned a response that is not the expected JSON.') from exc

    for source in sources_listed:
        if source.get('source_id') == source_id:
            if source.get('lifecycle_state') != 'approved' or not source.get('enabled'):
                raise SetupError('Source exists but is not approved and enabled.')
            if source.get('owner') != owner.strip():
                raise SetupError('Source exists with a different owner; it must match the event token identity.')
            return source
    raise SetupError('Source is not in the list after approval.')


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Register and approve the Windchill PLM source.')
    parser.add_argument('--owner', default=os.getenv('EIF_PLM_SOURCE_OWNER', ''),
                        help='identity behind SPEED_EVENT_TOKEN (or set EIF_PLM_SOURCE_OWNER)')
    parser.add_argument('--source-id', default=DEFAULT_SOURCE_ID)
    parser.add_argument('--base', default=os.getenv('EIF_PLM_DATA_BASE', '').strip() or own_service_url('data-pipeline'))
    args = parser.parse_args(argv)
    try:
        source = register_source(base=args.base, token=os.getenv('SPEED_PATH_APPROVAL_TOKEN', '').strip(),
                                 read_token=os.getenv('GRAPH_READ_TOKEN', '').strip(),
                                 source_id=args.source_id, owner=args.owner)
    except (SetupError, httpx.HTTPError) as exc:
        print(f'Setup failed: {exc}', file=sys.stderr)
        return 2
    print(f"Source '{source['source_id']}' is approved and enabled, owner '{source['owner']}'.")
    print(f"Set EIF_PLM_SOURCE_ID={source['source_id']} for the poller.")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
