"""Exports: module ABox (Turtle), SHACL validation, OWL RL change-propagation check, CEIM records."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, RDFS, XSD

from .model import MODULE_ROOT, ONTOLOGY_FILE, Dataset

COEM = Namespace("https://depo.example.org/modules/computer-oem-npi/1.0/")
DATA = Namespace("https://depo.example.org/modules/computer-oem-npi/data/")
SHAPES_FILE = MODULE_ROOT / "ontology" / "computer-oem-npi-v1-shapes.ttl"
MAPPING_STANDARD = "computer-oem"


def _iri(kind: str, ident: str) -> URIRef:
    return DATA[f"{kind}/{ident}"]


def to_graph(ds: Dataset, snapshots: list[dict], *, findings: dict[str, list[dict]] | None = None,
             recommendations: dict[str, dict] | None = None, include_notices: bool = True) -> Graph:
    g = Graph()
    g.bind("coem", COEM)
    g.bind("data", DATA)
    defs = ds.definitions
    used_defs: set[str] = set()
    for snap in snapshots:
        resolved = snap["resolved"]
        cfg = _iri("configuration", f"{snap['id']}-r{snap['revision']}")
        g.add((cfg, RDF.type, COEM.GoldenConfiguration if snap["status"] == "golden" else COEM.CandidateConfiguration))
        g.add((cfg, RDFS.label, Literal(f"{snap['id']} revision {snap['revision']} ({snap['status']})")))
        g.add((cfg, COEM.revision, Literal(str(snap["revision"]))))
        g.add((cfg, COEM.contentHash, Literal(snap["content_hash"], datatype=XSD.string)))
        g.add((cfg, COEM.evidenceMode, Literal("synthetic")))
        platform = ds.platform(resolved["platform"])
        plt = _iri("platform", platform["id"])
        g.add((plt, RDF.type, COEM[platform["class"]]))
        g.add((plt, RDFS.label, Literal(platform["name"])))
        g.add((plt, COEM.revision, Literal(platform["revision"])))
        g.add((cfg, COEM.forPlatform, plt))
        mkt = _iri("market", resolved["market"])
        g.add((mkt, RDF.type, COEM.Market))
        g.add((cfg, COEM.forMarket, mkt))
        profiles = {}
        for kind in ("Hardware", "Firmware", "Software"):
            prof = _iri("profile", f"{snap['id']}-r{snap['revision']}-{kind.lower()}")
            profiles[kind] = prof
        for comp in resolved["components"]:
            d = _iri("definition", f"{comp['definition']}-{comp['revision']}")
            used_defs.add(comp["definition"])
            g.add((cfg, COEM.hasComponent, d))
            opt = _iri("option", comp["option"])
            g.add((opt, RDF.type, COEM.Option))
            g.add((opt, COEM.realizedBy, d))
            g.add((opt, COEM.quantity, Literal(comp["quantity"], datatype=XSD.integer)))
            g.add((cfg, COEM.selectsOption, opt))
            for kind in ("Hardware", "Firmware", "Software"):
                if ds.is_a(comp["class"], f"{kind}Definition"):
                    g.add((profiles[kind], RDF.type, COEM[f"{kind}Profile"]))
                    g.add((profiles[kind], COEM.profileIncludes, d))
                    g.add((cfg, COEM[f"has{kind}Profile"], profiles[kind]))
        for q in ds.raw.get("qualifications", []):
            tested = {c["option"] for c in resolved["components"]}
            if q["platform"] == platform["id"] and set(q["tested_selection"]) == tested:
                qr = _iri("qualification", q["id"])
                g.add((qr, RDF.type, COEM.QualificationRecord))
                g.add((qr, RDFS.label, Literal(f"{q['id']} {q['test_type']} {q['result']}")))
                g.add((cfg, COEM.qualifiedBy, qr))
        if snap.get("approval"):
            apr = _iri("approval", snap["approval"]["id"])
            g.add((apr, RDF.type, COEM.ApprovalRecord))
            g.add((apr, RDFS.label, Literal(f"{snap['approval']['role']} {snap['approval']['date']}")))
            g.add((cfg, COEM.hasApproval, apr))
        if snap.get("revision_of"):
            base_id, base_rev = snap["revision_of"].rsplit(" r", 1)
            g.add((cfg, COEM.revisionOf, _iri("configuration", f"{base_id}-r{base_rev}")))
        for f in (findings or {}).get(snap["content_hash"], []):
            fi = _iri("finding", f"{snap['id']}-r{snap['revision']}-{f['rule']}")
            g.add((fi, RDF.type, COEM.Finding))
            rule = _iri("rule", f"{f['rule']}-{f['rule_version']}")
            g.add((rule, RDF.type, COEM.EngineeringRule))
            g.add((fi, COEM.evaluatesRule, rule))
            g.add((fi, COEM.outcome, Literal(f["outcome"])))
            g.add((fi, COEM.explanation, Literal(f["explanation"])))
            g.add((fi, COEM.assessesConfiguration, cfg))
        rec = (recommendations or {}).get(snap["content_hash"])
        if rec:
            ri = _iri("recommendation", f"{snap['id']}-r{snap['revision']}")
            g.add((ri, RDF.type, COEM.LaunchRecommendation))
            g.add((ri, COEM.recommendation, Literal(rec["recommendation"])))
            g.add((ri, COEM.assessesConfiguration, cfg))
            g.add((ri, COEM.explanation, Literal(rec["authorization"])))
    for def_id in sorted(used_defs):
        definition = defs[def_id]
        d = _iri("definition", f"{def_id}-{definition['revision']}")
        g.add((d, RDF.type, COEM[definition["class"]]))
        g.add((d, RDFS.label, Literal(definition["name"])))
        g.add((d, COEM.revision, Literal(definition["revision"])))
        for a in ds.raw.get("source_approvals", []):
            if a["definition"] == def_id and a["revision"] == definition["revision"]:
                sa = _iri("source-approval", f"{def_id}-{a['revision']}-{a['supplier']}")
                g.add((sa, RDF.type, COEM.SourceApproval))
                g.add((sa, COEM.approvesDefinition, d))
                sup = _iri("supplier", a["supplier"])
                g.add((sup, RDF.type, COEM.Supplier))
                g.add((sa, COEM.approvesSupplier, sup))
                g.add((sa, COEM.approvalStatus, Literal(a["status"])))
    if include_notices:
        for n in ds.raw.get("notices", []):
            ni = _iri("notice", n["id"])
            g.add((ni, RDF.type, COEM[n["kind"]]))
            g.add((ni, RDFS.label, Literal(n["summary"])))
            g.add((ni, COEM.affectsDefinition, _iri("definition", f"{n['definition']}-{n['revision']}")))
            g.add((ni, COEM.effectiveFrom, Literal(n["effective_from"], datatype=XSD.date)))
    return g


def add_variability(g: Graph, ds: Dataset, platform_ids: list[str] | None = None) -> Graph:
    """Vertical structure (variant BOM): platform -> selection domain -> every permitted option -> definition
    revision, with hardware/firmware/software classes, plus supplier approvals, qualification scope and
    declared constraints, so horizontal and vertical traceability can be followed in the graph."""
    defs = ds.definitions
    for platform in ds.raw["platforms"]:
        if platform_ids and platform["id"] not in platform_ids:
            continue
        plt = _iri("platform", platform["id"])
        g.add((plt, RDF.type, COEM[platform["class"]]))
        g.add((plt, RDFS.label, Literal(platform["name"])))
        g.add((plt, COEM.revision, Literal(platform["revision"])))
        for domain in platform["domains"]:
            dom = _iri("domain", f"{platform['id']}-{domain['id']}")
            g.add((dom, RDF.type, COEM.SelectionDomain))
            g.add((dom, RDFS.label, Literal(f"{platform['name']}: {domain['label']} ({domain['min']}..{domain['max']})")))
            g.add((plt, COEM.definesDomain, dom))
            for option in domain["options"]:
                definition = defs[option["definition"]]
                opt = _iri("option", option["id"])
                d = _iri("definition", f"{definition['id']}-{definition['revision']}")
                g.add((opt, RDF.type, COEM.Option))
                markets = f" [{', '.join(option['markets'])}]" if option.get("markets") else ""
                g.add((opt, RDFS.label, Literal(f"{option['quantity']} x {definition['name']}{markets}")))
                g.add((opt, COEM.quantity, Literal(option["quantity"], datatype=XSD.integer)))
                g.add((dom, COEM.hasOption, opt))
                g.add((opt, COEM.realizedBy, d))
                g.add((d, RDF.type, COEM[definition["class"]]))
                g.add((d, RDFS.label, Literal(f"{definition['name']} rev {definition['revision']}")))
                g.add((d, COEM.revision, Literal(definition["revision"])))
                for m in option.get("markets", []):
                    g.add((opt, COEM.forMarket, _iri("market", m)))
        for constraint in platform.get("constraints", []):
            c = _iri("constraint", constraint["id"])
            g.add((c, RDF.type, COEM.SelectionConstraint))
            g.add((c, RDFS.label, Literal(f"{constraint.get('rule')}: {constraint.get('explanation', constraint['type'])}")))
            g.add((c, COEM.constrainsPlatform, plt))
        for q in ds.raw.get("qualifications", []):
            if q["platform"] != platform["id"]:
                continue
            qr = _iri("qualification", q["id"])
            g.add((qr, RDF.type, COEM.QualificationRecord))
            g.add((qr, RDFS.label, Literal(f"{q['id']} {q['stage']} {q['test_type']} {q['result']}")))
            for option_id in q["tested_selection"]:
                g.add((qr, COEM.selectsOption, _iri("option", option_id)))
    for m in ds.raw["markets"]:
        mi = _iri("market", m["id"])
        g.add((mi, RDF.type, COEM.Market))
        g.add((mi, RDFS.label, Literal(m["name"])))
    for s in ds.raw["suppliers"]:
        si = _iri("supplier", s["id"])
        g.add((si, RDF.type, COEM.Supplier))
        g.add((si, RDFS.label, Literal(s["name"])))
    for a in ds.raw.get("source_approvals", []):
        sa = _iri("source-approval", f"{a['definition']}-{a['revision']}-{a['supplier']}")
        g.add((sa, RDF.type, COEM.SourceApproval))
        g.add((sa, RDFS.label, Literal(f"{a['supplier']} {a['status']} for {a['definition']} rev {a['revision']}")))
        g.add((sa, COEM.approvesDefinition, _iri("definition", f"{a['definition']}-{a['revision']}")))
        g.add((sa, COEM.approvesSupplier, _iri("supplier", a["supplier"])))
        g.add((sa, COEM.approvalStatus, Literal(a["status"])))
    return g


def importable_ontology(graph: Graph, version: str = "1.0.0") -> Graph:
    """TBox + instance graph as one ontology document for Import -> Create ontology."""
    from rdflib.namespace import OWL

    doc = Graph()
    doc.parse(ONTOLOGY_FILE, format="turtle")
    for triple in graph:
        doc.add(triple)
    # Align module individuals with the shared CEIM types declared by coem:ceimType (on the class or an
    # ancestor), so shared services such as business-context retrieval treat them as business instances.
    ceim = Namespace("https://depo.example.org/ceim/0.1/")
    def ceim_type(cls, seen=()):
        for value in doc.objects(cls, COEM.ceimType):
            return str(value)
        for parent in doc.objects(cls, RDFS.subClassOf):
            if parent not in seen:
                found = ceim_type(parent, seen + (cls,))
                if found:
                    return found
        return None
    for individual, cls in list(graph.subject_objects(RDF.type)):
        if str(cls).startswith(str(COEM)):
            name = ceim_type(cls)
            if name:
                doc.add((individual, RDF.type, ceim[name]))
    doc.bind("coem", COEM)
    doc.bind("data", DATA)
    return doc


def shacl_report(ds: Dataset, snapshots: list[dict]) -> tuple[bool, str]:
    from pyshacl import validate

    data = to_graph(ds, snapshots, include_notices=False)
    conforms, _graph, text = validate(data, shacl_graph=Graph().parse(SHAPES_FILE, format="turtle"),
                                      ont_graph=Graph().parse(ONTOLOGY_FILE, format="turtle"),
                                      inference="rdfs", abort_on_first=False, allow_warnings=False)
    return bool(conforms), str(text)


def infer_change_propagation(graph: Graph) -> list[tuple[str, str]]:
    """Apply the ontology's role chains (affectsDefinition o hasComponent^-1 -> impactsConfiguration)
    with a small OWL RL closure in an isolated copy, and return the inferred pairs."""
    import owlrl

    work = Graph()
    for triple in graph:
        work.add(triple)
    work.parse(ONTOLOGY_FILE, format="turtle")
    owlrl.DeductiveClosure(owlrl.OWLRL_Semantics).expand(work)
    return sorted((str(s), str(o)) for s, o in work.subject_objects(COEM.impactsConfiguration))


def source_records(ds: Dataset, snap: dict, notice_id: str | None = None) -> dict[str, list[dict]]:
    """Raw module records in the computer-oem mapping-pack vocabulary, as a QMS would send them."""
    resolved = snap["resolved"]
    platform = ds.platform(resolved["platform"])
    cfg_id = f"{snap['id']}-r{snap['revision']}"
    raw_entities = [
        {"source_type": "Platform", "source_id": platform["id"], "attributes": {"name": platform["name"], "kind": platform["class"], "revision": platform["revision"]}},
        {"source_type": "ResolvedConfiguration", "source_id": cfg_id, "attributes": {"name": f"{snap['id']} r{snap['revision']}", "status": snap["status"], "content_hash": snap["content_hash"], "revision": str(snap["revision"])}},
    ]
    raw_relationships = []
    for comp in resolved["components"]:
        did = f"{comp['definition']}-{comp['revision']}"
        source_type = "SystemBoard" if comp["class"] == "SystemBoard" else "EngineeringDefinition"
        raw_entities.append({"source_type": source_type, "source_id": did,
                             "attributes": {"name": ds.definitions[comp["definition"]]["name"], "kind": comp["class"], "revision": comp["revision"]}})
        raw_relationships.append({"source_type": "ConfigurationSelects", "source_id": cfg_id, "target_id": did})
    if notice_id:
        notice = next(n for n in ds.raw["notices"] if n["id"] == notice_id)
        raw_entities.append({"source_type": "SupplierNotice", "source_id": notice["id"], "attributes": {"name": notice["summary"], "notice_kind": notice["kind"], "status": notice["status"]}})
        raw_relationships.append({"source_type": "NoticeImpacts", "source_id": notice["id"], "target_id": cfg_id})
    return {"entities": raw_entities, "relationships": raw_relationships}


def ceim_records(ds: Dataset, snap: dict, notice_id: str | None = None) -> dict[str, Any]:
    """Normalize module records through the shared CEIM mapping pack (data/ceim/mapping-packs/computer-oem.json)."""
    root = MODULE_ROOT.parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from backend.ceim.contract import CEIMContract

    contract = CEIMContract()
    raw = source_records(ds, snap, notice_id)
    entities = [contract.normalize_entity(standard=MAPPING_STANDARD, record=r) for r in raw["entities"]]
    relationships = [contract.normalize_relationship(standard=MAPPING_STANDARD, record=r) for r in raw["relationships"]]
    return {"entities": entities, "relationships": relationships,
            "validation": contract.validate_projection(entities=entities, relationships=relationships)}
