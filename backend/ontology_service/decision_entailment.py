"""A bounded, advisory OWL-DL test over a named option in a scoped projection."""
from hashlib import sha256

from pydantic import BaseModel, ConfigDict, Field
from rdflib import Graph, OWL, RDF, URIRef

from backend.ceim.contract import contract
from backend.ceim.decision_validation import DEC, read_case
from .owl_dl import inspect_graph, semantic_dependencies


class DecisionEntailmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_iri: str = Field(max_length=1024, pattern=r"^(https?://|urn:)\S+$")
    change_request_iri: str = Field(max_length=1024, pattern=r"^(https?://|urn:)\S+$")
    option_iri: str = Field(max_length=1024, pattern=r"^(https?://|urn:)\S+$")
    turtle: str = Field(min_length=1, max_length=250_000)


def check_option_links(request: DecisionEntailmentRequest) -> dict:
    facts, case = read_case(request.turtle, request.case_iri, request.change_request_iri)
    option = URIRef(request.option_iri)
    if (case, DEC.option, option) not in facts:
        raise ValueError("The selected option is not linked to the decision case")

    model = (contract.root / "ceim-decision-v1.ttl").read_bytes()
    graph = Graph().parse(data=model, format="turtle")
    for subject, predicate, target in facts:
        graph.add((subject, predicate, target))
        graph.add((subject, RDF.type, OWL.NamedIndividual))
        if predicate != RDF.type:
            graph.add((target, RDF.type, OWL.NamedIndividual))

    def inspect():
        digest = sha256(graph.serialize(format="turtle", encoding="utf-8")).hexdigest()
        return inspect_graph(graph, artifact_sha256=digest)

    result = {
        "case_iri": request.case_iri, "change_request_iri": request.change_request_iri,
        "option_iri": request.option_iri, "inferred_type": str(DEC.RootAndEscapeLinkedOption),
        "status": "unknown", "authority_verified": False, "advisory_only": True,
        "ontology_sha256": sha256(model).hexdigest(),
        "projection_sha256": sha256(request.turtle.encode("utf-8")).hexdigest(),
        "reasoning_dependencies": semantic_dependencies(),
    }
    baseline = inspect()
    if baseline["status"] != "consistent" or not baseline.get("consistency_verified"):
        return {**result, "reason": baseline.get("reason") or "baseline_consistency_required"}

    # Under OWL direct semantics, a consistent baseline entails a class assertion
    # if asserting disjoint membership for that individual makes it inconsistent.
    negation = URIRef("urn:eif:reasoning:decision-negation:" + result["projection_sha256"])
    if any(negation in triple for triple in graph):
        raise ValueError("Decision projection uses a reserved reasoning identifier")
    graph.add((negation, RDF.type, OWL.Class))
    graph.add((negation, OWL.disjointWith, DEC.RootAndEscapeLinkedOption))
    graph.add((option, RDF.type, negation))
    probe = inspect()
    if not probe.get("consistency_verified"):
        return {**result, "reason": probe.get("reason") or "entailment_check_unavailable"}
    return {**result, "status": "entailed" if probe["status"] == "inconsistent" else "not_entailed"}
