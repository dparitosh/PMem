"""Load-EIF-Demo step: put the ontologies shipped with EIF into the ontology catalog and request review.

Shipped: the Decision ontology 1.1 (business layer) and QIF quality characteristics (ISO 23952; the Bill of
Characteristics with its QIF and AP242 alignment, standards layer). Safe to run again: an ontology whose family is
already on the ontology stack is left alone. Approval and publication stay with the ontology owner. Prints one JSON
line with a result per ontology; tokens come from the environment and are never printed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[3]
SHIPPED = (
    {'family': 'Decision ontology', 'name': 'Decision ontology 1.1', 'prefix': 'ceim_decision_1_1',
     'source': 'eif-demo:decision-ontology-1.1', 'description': 'Terms EIF uses to check an engineering decision (shipped with EIF).',
     'files': (ROOT / 'data' / 'ceim' / 'ceim-decision-v1.1.ttl',)},
    {'family': 'QIF', 'name': 'QIF quality characteristics 1.0', 'prefix': 'qif_quality_characteristics',
     'source': 'eif-demo:qif-quality-characteristics-1.0',
     'description': 'QIF (ISO 23952) characteristics, datums and measurement results, as a Bill of Characteristics aligned to AP242 and CEIM (shipped with EIF).',
     'files': (ROOT / 'ontology' / 'bill_of_characteristics.ttl', ROOT / 'ontology' / 'qif_ap242_boc_alignment.ttl')},
)
SOURCE = SHIPPED[0]['files'][0]


def current(stack: dict, family: str) -> dict | None:
    for layer in stack.get('layers') or []:
        for item in layer.get('ontologies') or []:
            if item.get('family') == family:
                return item
    return None


def artifact(entry: dict) -> bytes:
    # Turtle files can be joined: each repeats its own @prefix lines.
    return b'\n'.join(path.read_bytes() for path in entry['files'])


def run(base: str, read_token: str, write_token: str, client: httpx.Client, shipped=SHIPPED) -> list[dict]:
    stack = client.get(f'{base}/api/v1/ontologies/stack', headers={'Authorization': f'Bearer {read_token}'})
    stack.raise_for_status()
    write = {'Authorization': f'Bearer {write_token}'}
    results = []
    for entry in shipped:
        found = current(stack.json(), entry['family'])
        if found:
            results.append({'family': entry['family'], 'status': 'present', 'ontology_id': found.get('ontology_id'), 'lifecycle': found.get('status')})
            continue
        reply = client.post(f'{base}/api/v1/ontologies/register', headers=write,
                            data={'ontology_name': entry['name'], 'prefix': entry['prefix'], 'source': entry['source'], 'description': entry['description']},
                            files={'artifact': (f"{entry['prefix']}.ttl", artifact(entry), 'text/turtle')})
        reply.raise_for_status()
        ontology_id = reply.json()['ontology_id']
        review = client.post(f'{base}/api/v1/ontologies/{ontology_id}/transition', headers=write,
                             json={'target': 'in_review', 'reason': f"Demo load: {entry['family']} shipped with EIF, ready for owner review."})
        review.raise_for_status()
        results.append({'family': entry['family'], 'status': 'registered', 'ontology_id': ontology_id,
                        'lifecycle': review.json().get('lifecycle_status', 'in_review')})
    return results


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
            print(json.dumps({'status': 'ok', 'ontologies': run(args.base.rstrip('/'), read_token, write_token, client)}))
        return 0
    except (httpx.HTTPError, KeyError, OSError, ValueError) as exc:
        status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
        print(json.dumps({'status': 'error', 'detail': f'{type(exc).__name__}' + (f' (HTTP {status})' if status else '')}))
        return 1


if __name__ == '__main__':
    sys.exit(main())
