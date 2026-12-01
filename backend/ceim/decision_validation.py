"""Read-only validation of a single CR-scoped decision projection."""
from hashlib import sha256

from rdflib import Graph, Namespace, RDF, URIRef

from backend.Services.shacl_service import ShaclValidationService
from backend.ceim.contract import contract


DEC = Namespace("https://depo.example.org/ceim/decision/1.0/")
CASE_TYPES = {DEC.DecisionCase, DEC.PermanentCorrectionCase}
ASSERTED_TYPES = CASE_TYPES | {
    DEC.Criterion, DEC.Option, DEC.Evidence, DEC.Finding, DEC.OccurrenceCauseFinding,
    DEC.EscapePointFinding, DEC.Disposition, DEC.EffectivenessResult,
}
LINKS = {
    DEC.changeRequest, DEC.affectedRevision, DEC.configuration, DEC.criterion, DEC.option,
    DEC.addressesFinding, DEC.verificationEvidence, DEC.sourceRecord, DEC.applicableRevision,
    DEC.disposition, DEC.effectivenessResult,
}


def read_case(turtle: str, case_iri: str, change_request_iri: str) -> tuple[Graph, URIRef]:
    graph = Graph()
    try:
        graph.parse(data=turtle, format="turtle")
    except (ValueError, SyntaxError, TypeError, IndexError) as exc:
        raise ValueError("Invalid decision projection Turtle") from exc
    if len(graph) > 4000:
        raise ValueError("Decision projection exceeds the assertion budget")
    for subject, predicate, target in graph:
        if not isinstance(subject, URIRef) or not isinstance(target, URIRef) or (
            target not in ASSERTED_TYPES if predicate == RDF.type else predicate not in LINKS
        ):
            raise ValueError("Use named decision records and declared links in the decision projection")
    case = URIRef(case_iri)
    cases = {subject for kind in CASE_TYPES for subject in graph.subjects(RDF.type, kind)}
    if cases != {case} or set(graph.objects(case, DEC.changeRequest)) != {URIRef(change_request_iri)}:
        raise ValueError("Decision projection must contain the selected case and Change Request")
    return graph, case


def validate_case(turtle: str, case_iri: str, change_request_iri: str) -> dict:
    graph, case = read_case(turtle, case_iri, change_request_iri)
    revisions = set(graph.objects(case, DEC.affectedRevision))
    configurations = set(graph.objects(case, DEC.configuration))
    option_evidence = {}
    required_findings = {DEC.OccurrenceCauseFinding, DEC.EscapePointFinding}
    if revisions and len(configurations) == 1:
        for option in graph.objects(case, DEC.option):
            covered = {kind: set() for kind in required_findings}
            references = []
            for finding in graph.objects(option, DEC.addressesFinding):
                finding_types = required_findings.intersection(graph.objects(finding, RDF.type))
                if len(finding_types) != 1:
                    continue
                for evidence in graph.objects(finding, DEC.verificationEvidence):
                    if (evidence, RDF.type, DEC.Evidence) not in graph:
                        continue
                    if set(graph.objects(evidence, DEC.configuration)) != configurations:
                        continue
                    sources = set(graph.objects(evidence, DEC.sourceRecord))
                    if len(sources) != 1:
                        continue
                    evidence_revisions = set(graph.objects(evidence, DEC.applicableRevision))
                    if evidence_revisions and evidence_revisions <= revisions:
                        kind = next(iter(finding_types))
                        covered[kind].update(evidence_revisions)
                        references.append({
                            "finding_iri": str(finding), "finding_type": str(kind),
                            "evidence_iri": str(evidence), "source_record_iri": str(next(iter(sources))),
                            "affected_revision_iris": sorted(map(str, evidence_revisions)),
                        })
            if all(coverage == revisions for coverage in covered.values()):
                option_evidence[str(option)] = sorted(
                    references, key=lambda row: (row["finding_iri"], row["evidence_iri"])
                )

    shapes = (contract.root / "ceim-decision-v1-shapes.ttl").read_bytes()
    ontology = (contract.root / "ceim-decision-v1.ttl").read_bytes()
    report = ShaclValidationService().validate_graph(graph, shacl_graph_str=shapes.decode("utf-8-sig"))
    permanent_correction = (case, RDF.type, DEC.PermanentCorrectionCase) in graph
    conforms = report["conforms"] and (not permanent_correction or bool(option_evidence))
    return {
        "case_iri": case_iri,
        "change_request_iri": change_request_iri,
        "affected_revision_iris": sorted(map(str, revisions)),
        "configuration_iris": sorted(map(str, configurations)),
        "conforms": conforms,
        "validation_status": "nonconformant" if report["conforms"] and not conforms else report["status"],
        "revision_matched_correction_options": sorted(option_evidence) if conforms else [],
        "option_source_evidence": option_evidence if conforms else {},
        "recorded_option_iris": sorted(map(str, set(graph.objects(case, DEC.option)))) if conforms else [],
        "authority_verified": False,
        "validation_errors": [] if not permanent_correction or option_evidence else [
            "No option has occurrence-cause and escape-point evidence covering the selected revisions and configuration."
        ],
        "ontology_sha256": sha256(ontology).hexdigest(),
        "shapes_sha256": sha256(shapes).hexdigest(),
        "projection_sha256": sha256(turtle.encode("utf-8")).hexdigest(),
        "report_text": report.get("report_text", ""),
        "advisory_only": True,
    }
