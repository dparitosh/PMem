"""Bounded structural inspection of Ontology-owned RDF artifacts."""
import hashlib
import os
from pathlib import Path
from typing import Any
from rdflib import Graph, RDF, OWL, RDFS, SKOS

ROOT = Path(__file__).resolve().parents[2]


def _allowed_path(value: str) -> Path:
    path = Path(str(value or "")).expanduser()
    if not path.is_absolute():
        path = ROOT / path
    path = path.resolve()
    configured = os.getenv("ONTOLOGY_AGENT_ALLOWED_ROOTS", "data;ontology;backend/test_data;ontology_uploads")
    roots = []
    for item in configured.split(";"):
        if not item.strip():
            continue
        root = Path(item.strip()).expanduser()
        roots.append((root if root.is_absolute() else ROOT / root).resolve())
    if not roots:
        raise ValueError("ONTOLOGY_AGENT_ALLOWED_ROOTS must contain an approved directory")
    if not path.is_file() or not any(path == root or root in path.parents for root in roots):
        raise ValueError("ontology_path must name an existing ontology file under an approved ontology data directory")
    max_bytes = int(os.getenv("ONTOLOGY_AGENT_MAX_BYTES", str(25 * 1024 * 1024)))
    if path.stat().st_size > max_bytes:
        raise ValueError(f"ontology file exceeds ONTOLOGY_AGENT_MAX_BYTES ({max_bytes} bytes)")
    if path.suffix.lower() not in {".owl", ".rdf", ".xml", ".ttl", ".nt", ".n3", ".jsonld"}:
        raise ValueError("ontology_path must use a supported RDF/OWL extension")
    return path


def _load(path: Path) -> Graph:
    from backend.ontology_service.catalog import OntologyCatalog, validate_rdf_input
    limit = int(os.getenv("ONTOLOGY_AGENT_MAX_BYTES", str(25 * 1024 * 1024)))
    if limit <= 0:
        raise ValueError("ONTOLOGY_AGENT_MAX_BYTES must be positive")
    with path.open("rb") as stream:
        content = stream.read(limit + 1)
    if len(content) > limit:
        raise ValueError("Ontology agent input exceeds the configured byte limit")
    if path.suffix.lower() in {".nt", ".n3"}:
        rdf_format = "nt" if path.suffix.lower() == ".nt" else "n3"
    else:
        rdf_format = OntologyCatalog._parse_ontology(content, path.name)["rdf_format"]
        validate_rdf_input(content, rdf_format)
    graph = Graph().parse(data=content, format=rdf_format)
    graph._depo_source_digest = hashlib.sha256(content).hexdigest()
    if not graph:
        raise ValueError("Ontology contains no RDF triples")
    return graph


def inspect_ontology(ontology_path: str) -> dict[str, Any]:
    path = _allowed_path(ontology_path)
    graph = _load(path)
    classes = set(graph.subjects(RDF.type, OWL.Class)) | set(graph.subjects(RDF.type, RDFS.Class))
    object_properties = set(graph.subjects(RDF.type, OWL.ObjectProperty))
    datatype_properties = set(graph.subjects(RDF.type, OWL.DatatypeProperty))
    annotation_properties = set(graph.subjects(RDF.type, OWL.AnnotationProperty))
    individuals = set(graph.subjects(RDF.type, OWL.NamedIndividual))
    typed_terms = [("Class", item) for item in classes]
    typed_terms += [("ObjectProperty", item) for item in object_properties]
    typed_terms += [("DatatypeProperty", item) for item in datatype_properties]
    typed_terms += [("AnnotationProperty", item) for item in annotation_properties]
    typed_terms.sort(key=lambda pair: (pair[0], str(pair[1])))
    term_index = []
    indexed_counts: dict[str, int] = {}
    for kind, term in typed_terms:
        indexed_counts[kind] = indexed_counts.get(kind, 0) + 1
        label = next((str(value) for predicate in (SKOS.prefLabel, RDFS.label)
                      for value in graph.objects(term, predicate) if str(value).strip()), "")
        term_index.append({"kind": kind, "iri": str(term), "label": label,
                           "domains": sorted(str(value) for value in graph.objects(term, RDFS.domain)),
                           "ranges": sorted(str(value) for value in graph.objects(term, RDFS.range))})
    return {
        "path": str(path.relative_to(ROOT)).replace("\\", "/") if ROOT in path.parents else path.name,
        "format": path.suffix.lower().lstrip("."),
        "engine": "rdflib",
        "artifact_digest": graph._depo_source_digest,
        "triples": len(graph),
        "classes": len(classes),
        "object_properties": len(object_properties),
        "datatype_properties": len(datatype_properties),
        "annotation_like_properties": len(annotation_properties),
        "individuals": len(individuals),
        "subclass_edges": len(set(graph.triples((None, RDFS.subClassOf, None)))),
        "domain_edges": len(set(graph.triples((None, RDFS.domain, None)))),
        "range_edges": len(set(graph.triples((None, RDFS.range, None)))),
        "ontology_iris": sorted({str(item) for item in graph.subjects(RDF.type, OWL.Ontology)}),
        "term_index": term_index,
        "term_index_truncated": len(typed_terms) > len(term_index),
        "warnings": [],
    }


def _resolve_ontology_path(ontology_path: str, ontology_id: str | None) -> str:
    if ontology_path:
        return ontology_path
    if not ontology_id:
        raise ValueError("ontology_id is required when ontology_path is not supplied")
    from backend.Services.ontology_upload_manager import OntologyUploadManager
    record = OntologyUploadManager.get_ontology(ontology_id)
    metadata = record.get("metadata") if record.get("status") == "success" else None
    if not metadata:
        from backend.ontology_service.catalog import catalog
        metadata = catalog.get(ontology_id)
        if metadata:
            # Resolve only catalog-owned paths, preserving directory containment.
            artifact = catalog.resolve_artifact_path(ontology_id, metadata)
            if not artifact.is_relative_to((catalog.root / ontology_id).resolve()) or not artifact.is_file():
                raise ValueError("Native ontology artifact is missing or outside its catalog directory")
            return str(artifact)
    metadata = metadata or {}
    source = str(metadata.get("file_path") or "")
    # An uploaded XSD or other source artifact may have a generated RDF/OWL
    # representation. Review that representation, not the non-RDF source.
    supported = {".owl", ".rdf", ".xml", ".ttl", ".nt", ".n3", ".jsonld"}
    generated = str(metadata.get("owl_file_path") or "")
    path = generated or (source if Path(source).suffix.lower() in supported else "")
    if not path:
        raise ValueError("The selected ontology has no readable source artifact")
    return path


def inspect_retained(ontology_id, expected_standard=None):
    if expected_standard:
        from .domain.taxonomy import OntologyTaxonomyService
        metadata = OntologyTaxonomyService._resolve_metadata(ontology_id)
        fields = ("ontology_name", "name", "prefix", "namespace", "source_namespace", "original_filename")
        markers = " ".join(str(metadata.get(field) or "") for field in fields).lower()
        if metadata.get("ontology_id") != ontology_id or expected_standard not in markers:
            raise ValueError("Selected ontology does not match the requested standard")
    summary = inspect_ontology(_resolve_ontology_path("", ontology_id))
    summary.pop("path", None)
    return {**summary, "ontology_id": ontology_id, "data_source": "retained-rdf-artifact"}
