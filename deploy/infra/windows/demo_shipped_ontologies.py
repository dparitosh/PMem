"""Load-EIF-Demo step: put the shipped Decision ontology into the ontology catalog and request review.

Safe to run again: when the ontology stack already has a Decision ontology, nothing is registered. Approval and
publication stay with the ontology owner. Prints one JSON line; tokens come from the environment and are never printed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / 'data' / 'ceim' / 'ceim-decision-v1.1.ttl'
FAMILY = 'Decision ontology'


def current(stack: dict) -> dict | None:
    for layer in stack.get('layers') or []:
        for item in layer.get('ontologies') or []:
            if item.get('family') == FAMILY:
                return item
    return None


def run(base: str, read_token: str, write_token: str, client: httpx.Client) -> dict:
    stack = client.get(f'{base}/api/v1/ontologies/stack', headers={'Authorization': f'Bearer {read_token}'})
    stack.raise_for_status()
    found = current(stack.json())
    if found:
        return {'status': 'present', 'ontology_id': found.get('ontology_id'), 'lifecycle': found.get('status')}
    write = {'Authorization': f'Bearer {write_token}'}
    reply = client.post(f'{base}/api/v1/ontologies/register', headers=write,
                        data={'ontology_name': 'Decision ontology 1.1', 'prefix': 'ceim_decision_1_1', 'source': 'eif-demo:decision-ontology-1.1',
                              'description': 'Terms EIF uses to check an engineering decision (shipped with EIF).'},
                        files={'artifact': (SOURCE.name, SOURCE.read_bytes(), 'text/turtle')})
    reply.raise_for_status()
    ontology_id = reply.json()['ontology_id']
    review = client.post(f'{base}/api/v1/ontologies/{ontology_id}/transition', headers=write,
                         json={'target': 'in_review', 'reason': 'Demo load: Decision ontology shipped with EIF, ready for owner review.'})
    review.raise_for_status()
    return {'status': 'registered', 'ontology_id': ontology_id, 'lifecycle': review.json().get('lifecycle_status', 'in_review')}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', required=True, help='Ontology service address, for example http://127.0.0.1:8011')
    args = parser.parse_args()
    read_token, write_token = os.environ.get('GRAPH_READ_TOKEN', '').strip(), os.environ.get('ONTOLOGY_APPROVAL_TOKEN', '').strip()
    if not read_token or not write_token:
        print(json.dumps({'status': 'error', 'detail': 'GRAPH_READ_TOKEN and ONTOLOGY_APPROVAL_TOKEN are required'}))
        return 1
    try:
        with httpx.Client(timeout=120, trust_env=False) as client:
            print(json.dumps(run(args.base.rstrip('/'), read_token, write_token, client)))
        return 0
    except (httpx.HTTPError, KeyError, OSError, ValueError) as exc:
        status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
        print(json.dumps({'status': 'error', 'detail': f'{type(exc).__name__}' + (f' (HTTP {status})' if status else '')}))
        return 1


if __name__ == '__main__':
    sys.exit(main())
