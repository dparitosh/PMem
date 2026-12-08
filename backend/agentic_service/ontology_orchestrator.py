"""Read-only ontology agent orchestration.

The agents produce evidence and reviewable plans. They never mutate PostgreSQL,
Neo4j, or ontology files. Publication remains owned by the existing
Semantic Bridge and Graph Service approval paths.
"""
from __future__ import annotations

import os
import re
import json
import hashlib
from typing import Any



def retained_ontology_summary(ontology_id, expected_standard=None):
    from urllib.parse import quote
    from backend.eif_platform.network import service_bearer_headers
    from backend.eif_platform.peer_http import peer_response
    from backend.eif_platform.service_urls import service_url

    if not re.fullmatch(r'[A-Za-z0-9_-]{1,200}', ontology_id or ''):
        raise ValueError('Select a registered ontology by its ID')
    base = service_url('ONTOLOGY_SERVICE_URL', 'http://127.0.0.1:8011/api/v1')
    if not base.endswith('/api/v1'):
        base += '/api/v1'
    endpoint = base + '/ontologies/' + quote(ontology_id, safe='') + '/artifact-structure'
    response = peer_response('GET', endpoint, budget=90,
                             headers=service_bearer_headers('GRAPH_READ_TOKEN', service_name='Ontology structure', endpoint=endpoint),
                             params={'expected_standard': expected_standard} if expected_standard else {})
    if response.status_code in (404, 422):
        raise ValueError('The selected ontology has no usable retained RDF artifact')
    response.raise_for_status()
    result = response.json()
    if (not isinstance(result, dict) or result.get('ontology_id') != ontology_id
            or not re.fullmatch('[a-f0-9]{64}', str(result.get('artifact_digest') or ''))
            or not isinstance(result.get('term_index'), list)):
        raise ValueError('Invalid retained ontology structure response')
    return result


def inspect_ontology(ontology_path):
    # Compatibility for the existing explicit, allowlisted local-file operation.
    from backend.ontology_service.artifact_inspection import inspect_ontology as inspect_file
    return inspect_file(ontology_path)


def _ontology_summary(payload):
    if payload.get('ontology_id'):
        return retained_ontology_summary(str(payload['ontology_id']))
    return inspect_ontology(str(payload.get('ontology_path') or ''))


def _instance_metadata(import_task_id: str | None, supplied: dict[str, Any] | None) -> dict[str, Any]:
    if supplied is not None:
        if not isinstance(supplied, dict):
            raise ValueError("instance_metadata must be an object")
        return supplied
    if not import_task_id:
        return {}
    from .bridge_jobs import BridgeSource
    return BridgeSource().instance_metadata(import_task_id)


def review_ontology(ontology_path: str) -> dict[str, Any]:
    return _review_summary(inspect_ontology(ontology_path))


def _review_summary(summary: dict[str, Any]) -> dict[str, Any]:
    issues = []
    if not summary["classes"]:
        issues.append({"severity": "high", "code": "NO_CLASSES", "message": "No OWL classes were detected."})
    if not summary["object_properties"] and not summary["datatype_properties"]:
        issues.append({"severity": "high", "code": "NO_PROPERTIES", "message": "No object or datatype properties were detected."})
    if summary["classes"] and not summary["domain_edges"]:
        issues.append({"severity": "medium", "code": "NO_DOMAIN_EDGES", "message": "No property domain edges were detected."})
    if summary["classes"] and not summary["range_edges"]:
        issues.append({"severity": "medium", "code": "NO_RANGE_EDGES", "message": "No property range edges were detected."})
    if not summary["individuals"]:
        issues.append({"severity": "low", "code": "NO_INDIVIDUALS", "message": "No ontology individuals were detected; this may be valid for a schema-only artifact."})
    return {"summary": summary, "issues": issues, "status": "review_required" if issues else "metadata_checks_passed",
            "review_scope": "declared_metadata_inventory", "logical_audit_performed": False,
            "coverage": {"metadata_inventory": True, "owl2_dl_profile": False,
                         "deductive_consistency": False, "shacl_conformance": False,
                         "instance_conformance": False, "business_equivalence": False}}


def plan_bridge(instance_metadata: dict[str, Any], ontology_path: str | None = None,
                ontology_summary: dict[str, Any] | None = None) -> dict[str, Any]:
    if not isinstance(instance_metadata, dict):
        raise ValueError("instance_metadata must be an object")
    fields = ("entities", "attributes", "relationships", "metadata")
    for field in fields:
        if field in instance_metadata and not isinstance(instance_metadata[field], list):
            raise ValueError(f"instance_metadata.{field} must be an array")
    plan = {
        "entity_to_class": len(instance_metadata.get("entities") or []),
        "attribute_to_dataproperty": len(instance_metadata.get("attributes") or []),
        "relationship_to_objectproperty": len(instance_metadata.get("relationships") or []),
        "metadata_to_annotation_or_provenance": len(instance_metadata.get("metadata") or []),
    }
    summary = ontology_summary if ontology_summary is not None else (inspect_ontology(ontology_path) if ontology_path else {})
    kind_for_field = {"entities": "Class", "attributes": "DatatypeProperty",
                      "relationships": "ObjectProperty", "metadata": "AnnotationProperty"}
    normalize = lambda value: re.sub(r"[\W_]+", "", str(value).casefold())
    if sum(plan.values()) > 2000:
        raise ValueError("Bridge planning supports at most 2000 source items; narrow the supplied metadata")
    index = {}
    for term in summary.get("term_index") or []:
        if not isinstance(term.get("iri"), str):
            continue  # an index entry without an IRI cannot be matched; skip it
        local_name = term.get("iri", "").rsplit("#", 1)[-1].rstrip("/").rsplit("/", 1)[-1]
        if "/" not in term.get("iri", ""):
            local_name = local_name.rsplit(":", 1)[-1]
        for value, evidence in ((term.get("label"), "label"), (local_name, "iri_local_name")):
            key = normalize(value) if value else ""
            if key:
                index.setdefault((term.get("kind"), key), {}).setdefault(term["iri"], (term, evidence))
    from .mapping_validation import check_mapping, source_duplicates
    duplicates = source_duplicates(instance_metadata)
    candidates = []
    items = []
    for field, kind in kind_for_field.items():
        for source in instance_metadata.get(field) or []:
            source_details = source
            if isinstance(source, dict):
                source = source.get("name") or source.get("label") or source.get("source")
            if not isinstance(source, str) or not source.strip():
                raise ValueError(f"instance_metadata.{field} items require a non-empty name")
            source_name = source.strip()
            key = normalize(source_name)
            matches = []
            for term, evidence in index.get((kind, key), {}).values():
                checks = check_mapping(source_details, term, summary, duplicates[field][source_name.casefold()] > 1)
                unresolved = [name for name, status in checks.items() if status in {'not_supplied', 'required', 'reasoning_required'}]
                matches.append({"source": source_name, "source_category": field,
                                "target_iri": term["iri"], "target_type": kind,
                                "evidence": f"exact_normalized_{evidence}",
                                "status": "invalid" if "failed" in checks.values() else "review_required",
                                "validation_checks": checks, "unresolved_checks": unresolved})
            items.append({"source": source_name, "source_category": field,
                          "status": "ambiguous" if len(matches) > 1 else "invalid" if len(matches) == 1 and matches[0]["status"] == "invalid" else "candidate" if matches else "unmatched",
                          "candidate_iris": [row["target_iri"] for row in matches[:3]],
                          "candidate_count": len(matches), "candidates_truncated": len(matches) > 3,
                          "validation_checks": matches[0]["validation_checks"] if len(matches) == 1 else {},
                          "unresolved_checks": matches[0]["unresolved_checks"] if len(matches) == 1 else [],
                          "rationale": "Exact names require semantic and human validation" if matches else
                                       "No exact name found in the inspected term index; further review is required"})
            if len(candidates) < 200:
                candidates.extend(matches[:min(3, 200 - len(candidates))])
    result: dict[str, Any] = {
        "ontology_summary": summary,
        "alignment_plan": plan,
        "alignment_candidates": candidates[:200],
        "alignment_items": items,
        "unmatched_count": sum(item["status"] == "unmatched" for item in items),
        "ambiguous_count": sum(item["status"] == "ambiguous" for item in items),
        "invalid_count": sum(item["status"] == "invalid" for item in items),
        "candidate_limit_reached": sum(item["candidate_count"] for item in items) > len(candidates) or bool(summary.get("term_index_truncated")),
        "required_validations": ["class_existence_check", "property_type_check", "domain_range_check", "approval_required"],
        "status": "review_required",
        "publication": "requires_human_approval",
        "llm": _llm_suggestion(plan, instance_metadata, {"terms": sorted(summary.get("term_index") or [], key=lambda term: term.get("iri") not in {item["target_iri"] for item in candidates[:20]})[:30], "candidates": candidates[:20],
            "artifact_digest": summary.get("artifact_digest"), "term_index_truncated": summary.get("term_index_truncated", False)}),
    }
    return result


def _llm_suggestion(plan: dict[str, int], instance_metadata: dict[str, Any], evidence=None) -> dict[str, Any]:
    """Return an optional bounded suggestion; never treat it as approval."""
    if os.getenv("ONTOLOGY_AGENT_LLM_ENABLED", "false").lower() != "true":
        return {"enabled": False, "mode": "deterministic-evidence-only"}
    try:
        import asyncio
        from .local_llm import review_ontology_evidence
        review = asyncio.run(review_ontology_evidence({**(evidence or {}), 'counts': plan, 'metadata_keys': sorted(instance_metadata)}))
        text = '\n'.join(item['question'] for item in review['questions']) + '\n' + review['limitations']
        return {"enabled": True, "status": "suggestion", "mode": "review-only", "text": text, "review": review}
    except Exception as exc:
        return {"enabled": True, "status": "unavailable", "mode": "review-only", "error_type": type(exc).__name__}


def orchestrate(payload: dict[str, Any]) -> dict[str, Any]:
    workflow_id = str(payload.get("workflow_id") or "ontology_review").strip()
    if workflow_id == "qif_ap242_review":
        return review_qif_ap242(payload)
    if workflow_id not in {"ontology_review", "semantic_bridge_plan"}:
        raise ValueError(f"Unknown ontology agent workflow: {workflow_id}")
    if workflow_id == 'semantic_bridge_plan':
        result = bridge_plan(payload)
        return {"workflow_id": workflow_id, "steps": [{"agent": "semantic_bridge_planner_agent", "status": "completed", "result": result}],
                "status": "completed", "publication": "requires_human_approval"}
    metadata = _instance_metadata(str(payload.get("import_task_id") or "") or None, payload.get("instance_metadata"))
    summary = _ontology_summary(payload)
    summary['data_source'] = 'retained-rdf-artifact'
    steps = [{"agent": "ontology_intake_agent", "status": "completed", "result": summary}]
    if workflow_id == "ontology_review":
        steps.append({"agent": "ontology_structure_review_agent", "status": "completed", "result": _review_summary(summary)})
    steps.append({"agent": "semantic_bridge_planner_agent", "status": "completed", "result": plan_bridge(metadata, ontology_summary=summary)})
    return {"workflow_id": workflow_id, "steps": steps, "status": "completed", "publication": "requires_human_approval"}


def intake(payload: dict[str, Any]) -> dict[str, Any]:
    return _ontology_summary(payload)


def structure_review(payload: dict[str, Any]) -> dict[str, Any]:
    summary = _ontology_summary(payload)
    if payload.get('artifact_digest') and payload['artifact_digest'] != summary['artifact_digest']:
        raise ValueError('Ontology artifact changed after intake')
    return _review_summary(summary)


def graph_planning_summary(ontology_id: str) -> dict[str, Any]:
    """Use current graph terms for operational mapping, never imply RDF reasoning."""
    from backend.eif_platform.graph_data_client import graph_data_client
    terms = graph_data_client.mapping_terms(ontology_id)
    if not terms:
        raise ValueError('No published graph terms exist for this ontology; publish it before graph-backed planning')
    indexed = [{"kind": term['kind'], "iri": term.get('iri') or '',
                "label": term['name'], "domains": term.get('domains') or [],
                "ranges": term.get('ranges') or [], "graph_element_id": term['element_id']}
               for term in terms if term.get('iri')]
    indexed.sort(key=lambda term: (term['kind'], term['iri'], term['graph_element_id']))
    if not indexed:
        raise ValueError('Published graph terms have no semantic IRIs; repair the projection before planning')
    import hashlib, json
    return {"engine": "neo4j", "data_source": "graph-service", "ontology_id": ontology_id,
            "graph_digest": hashlib.sha256(json.dumps(indexed, sort_keys=True).encode()).hexdigest(),
            "term_index": indexed, "term_index_truncated": False,
            "ontology_iris": [], "warnings": ['Graph projection is not a complete RDF/OWL reasoning model'],
            "formal_reasoning_performed": False}


def bridge_plan(payload: dict[str, Any]) -> dict[str, Any]:
    metadata = _instance_metadata(str(payload.get("import_task_id") or "") or None, payload.get("instance_metadata"))
    ontology_id = str(payload.get('ontology_id') or '').strip()
    source = payload.get('data_source') or ('artifact' if payload.get('artifact_digest') or not ontology_id else 'neo4j')
    if source not in {'neo4j', 'artifact'}:
        raise ValueError('data_source must be neo4j or artifact')
    if source == 'neo4j':
        if payload.get('artifact_digest'):
            raise ValueError('An artifact-bound review must use the retained artifact, not a graph projection')
        if not ontology_id:
            raise ValueError('ontology_id is required for graph-backed planning')
        summary = graph_planning_summary(ontology_id)
        if payload.get('graph_digest') and payload['graph_digest'] != summary['graph_digest']:
            raise ValueError('Graph terms changed after intake; review the current graph again')
    else:
        summary = _ontology_summary(payload)
        summary['data_source'] = 'retained-rdf-artifact'
        if payload.get('artifact_digest') and payload['artifact_digest'] != summary['artifact_digest']:
            raise ValueError('Ontology artifact changed after intake')
    return plan_bridge(metadata, ontology_summary=summary)


def review_qif_ap242(payload: dict[str, Any]) -> dict[str, Any]:
    """Produce bounded, read-only candidates from two retained ontology versions."""
    qif_id = str(payload.get("qif_ontology_id") or "").strip()
    target_id = str(payload.get("ap242_ontology_id") or "").strip()
    if not qif_id or not target_id or qif_id == target_id:
        raise ValueError("Two distinct registered QIF and AP242 ontology IDs are required")
    source = retained_ontology_summary(qif_id, 'qif')
    target = retained_ontology_summary(target_id, 'ap242')
    fields = {"Class": "entities", "DatatypeProperty": "attributes", "ObjectProperty": "relationships", "AnnotationProperty": "metadata"}
    metadata = {field: [] for field in fields.values()}
    for term in source.get("term_index") or []:
        field = fields.get(term.get("kind"))
        if field:
            metadata[field].append(term.get("label") or term.get("iri", "").rsplit("#", 1)[-1].rsplit("/", 1)[-1])
    if not any(metadata.values()):
        raise ValueError("The QIF ontology contains no inspectable typed terms")
    plan = plan_bridge(metadata, ontology_summary=target)
    source_index = {}
    for term in source.get("term_index") or []:
        field = fields.get(term.get("kind"))
        name = term.get("label") or term.get("iri", "").rsplit("#", 1)[-1].rsplit("/", 1)[-1]
        if field:
            source_index.setdefault((field, name), set()).add(term.get("iri"))
    for candidate in plan.get("alignment_candidates") or []:
        identities = sorted(value for value in source_index.get((candidate["source_category"], candidate["source"]), set()) if value)
        candidate["source_iris"] = identities
        candidate["source_identity_ambiguous"] = len(identities) != 1
        candidate["qif_ontology_id"] = qif_id
        candidate["ap242_ontology_id"] = target_id
    return {"workflow_id": "qif_ap242_review", "qif_ontology_id": qif_id, "ap242_ontology_id": target_id,
        "status": "review_required", "publication": "requires_human_approval",
        "scope": "Schema-name candidates only; no instance links, unit conversions or engineering equivalences established",
        "source_truncated": bool(source.get("term_index_truncated")),
        "checks_required": ["QIF/AP242 schema version", "part revision and instance identity", "PMI and characteristic meaning", "units and coordinates", "datatype and cardinality", "reference and provenance resolution"],
        "steps": [{"agent": "qif_structure_review_agent", "result": _review_summary(source)},
                  {"agent": "ap242_structure_review_agent", "result": _review_summary(target)},
                  {"agent": "qif_ap242_mapping_planner", "result": plan}]}
