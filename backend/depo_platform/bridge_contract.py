"""Shared deterministic identities for ingestion and Semantic Bridge publication."""
import hashlib
import json


class BridgeConflict(ValueError):
    pass


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),default=str).encode()).hexdigest()


def canonical_lookup(value):
    if isinstance(value,dict): return {key:canonical_lookup(item) for key,item in value.items()}
    if isinstance(value,(list,tuple,set)): return sorted((canonical_lookup(item) for item in value),key=digest)
    return value


def bridge_findings(row):
    """Only declared identity predicates trigger identity adjudication.

    Instance classification is not identity. Never fabricate ABox SHACL coverage
    from a classification candidate or its heuristic similarity score.
    """
    predicate = row.get('predicate') or row.get('mapping_predicate') or row.get('mapping_type')
    if predicate in {'http://www.w3.org/2002/07/owl#sameAs', 'owl:sameAs', 'sameAs'}:
        return ['identity_requires_domain_review']
    return []
