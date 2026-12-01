"""Rule engines and the gate recommendation. Rules and the gate policy come from the registry."""
from __future__ import annotations

from datetime import date
from typing import Any, Callable

from . import golden as golden_mod
from . import solver
from .model import Dataset

PASS, FAIL, UNKNOWN, NA, EXCEPTION = "PASS", "FAIL", "UNKNOWN", "NOT_APPLICABLE", "EXCEPTION"


def _finding(rule: dict, outcome: str, explanation: str, **detail: Any) -> dict[str, Any]:
    return {"rule": rule["id"], "rule_version": rule["version"], "engine": rule["engine"], "severity": rule["severity"],
            "classification": rule["classification"], "outcome": outcome, "explanation": explanation, **detail}


def _applies(ds: Dataset, rule: dict, platform: dict) -> bool:
    return any(ds.is_a(platform["class"], cls) for cls in rule.get("applies_to", ["Platform"]))


def _components(ctx: dict) -> list[dict]:
    return ctx["resolved"]["components"]


# ---------- engines ----------
def engine_solver(ds: Dataset, rule: dict, ctx: dict) -> dict:
    platform = ds.platform(ctx["resolved"]["platform"])
    declared = [c for c in platform.get("constraints", []) if c.get("rule") == rule["id"]]
    if not declared:
        return _finding(rule, NA, "No constraint for this rule is declared on the platform.")
    selection = [c["option"] for c in _components(ctx)]
    violations = [v for v in solver.check(ds, platform["id"], selection, ctx["resolved"]["market"]) if v.get("rule") == rule["id"]]
    if violations:
        return _finding(rule, FAIL, "; ".join(v["message"] for v in violations), violations=violations)
    return _finding(rule, PASS, f"{len(declared)} declared constraint(s) hold.", constraints=[c["id"] for c in declared])


def engine_source_approval(ds: Dataset, rule: dict, ctx: dict) -> dict:
    on = date.fromisoformat(ctx["evaluation_date"])
    classes = rule.get("parameters", {}).get("definition_classes", ["EngineeringDefinition"])
    missing, pending = [], []
    for c in _components(ctx):
        if not any(ds.is_a(c["class"], cls) for cls in classes):
            continue
        records = [a for a in ds.raw.get("source_approvals", []) if a["definition"] == c["definition"] and a["revision"] == c["revision"]]
        effective = [a for a in records if a["status"] == "approved" and date.fromisoformat(a["effective_from"]) <= on
                     and (not a.get("effective_to") or on <= date.fromisoformat(a["effective_to"]))]
        if effective:
            continue
        (pending if any(a["status"] == "pending" for a in records) else missing).append(f"{c['definition']}@{c['revision']}")
    if missing:
        return _finding(rule, FAIL, f"No approved source: {missing}", missing=missing, pending=pending)
    if pending:
        return _finding(rule, UNKNOWN, f"Source approval pending: {pending}", pending=pending)
    return _finding(rule, PASS, "Every selected revision has an approved, effective source.")


def engine_material_declaration(ds: Dataset, rule: dict, ctx: dict) -> dict:
    classes = rule.get("parameters", {}).get("definition_classes", ["HardwareDefinition"])
    on = date.fromisoformat(ctx["evaluation_date"])
    market = ctx["resolved"]["market"]
    missing = []
    for c in _components(ctx):
        if not any(ds.is_a(c["class"], cls) for cls in classes):
            continue
        ok = any(d["definition"] == c["definition"] and d["revision"] == c["revision"] and market in d.get("jurisdictions", [])
                 and on <= date.fromisoformat(d["valid_to"]) for d in ds.raw.get("material_declarations", []))
        if not ok:
            missing.append(f"{c['definition']}@{c['revision']}")
    if missing:
        return _finding(rule, UNKNOWN, f"Missing or out-of-scope declarations (not treated as compliant): {missing}", missing=missing)
    return _finding(rule, PASS, "Declarations present, in scope and valid.")


def engine_notice_impact(ds: Dataset, rule: dict, ctx: dict) -> dict:
    hits = []
    for notice in ds.raw.get("notices", []):
        if notice.get("status") != "active":
            continue
        for c in _components(ctx):
            if c["definition"] == notice["definition"] and c["revision"] == notice["revision"]:
                hits.append({"notice": notice["id"], "kind": notice["kind"], "definition": c["definition"], "revision": c["revision"],
                             "effective_from": notice["effective_from"]})
    if hits:
        return _finding(rule, FAIL, "Active supplier notice requires change assessment: " + ", ".join(h["notice"] for h in hits), notices=hits)
    return _finding(rule, PASS, "No active supplier notice affects the selected revisions.")


def engine_qualification_scope(ds: Dataset, rule: dict, ctx: dict) -> dict:
    platform = ds.platform(ctx["resolved"]["platform"])
    selection = {c["option"] for c in _components(ctx)}
    required: list[str] = []
    for policy in ds.raw.get("qualification_policy", []):
        if ds.is_a(platform["class"], policy["platform_class"]):
            required = policy["required_test_types"]
            break
    if not required:
        return _finding(rule, UNKNOWN, "No qualification policy applies to this platform class.")
    status = {}
    for test_type in required:
        records = [q for q in ds.raw.get("qualifications", []) if q["platform"] == platform["id"] and q["test_type"] == test_type]
        exact = [q for q in records if set(q["tested_selection"]) == selection]
        if any(q["result"] == "pass" for q in exact):
            status[test_type] = "pass"
        elif any(q["result"] == "fail" for q in exact):
            status[test_type] = "fail"
        else:
            status[test_type] = "scope_mismatch" if records else "missing"
    if "fail" in status.values():
        return _finding(rule, FAIL, f"Qualification failed: {status}", coverage=status)
    if any(v != "pass" for v in status.values()):
        return _finding(rule, UNKNOWN, f"Qualification not established for this exact configuration: {status}", coverage=status)
    return _finding(rule, PASS, f"All required test types passed on this exact scope: {sorted(status)}", coverage=status)


def engine_golden_integrity(ds: Dataset, rule: dict, ctx: dict) -> dict:
    snap = ctx.get("snapshot")
    if not snap:
        return _finding(rule, NA, "Not a Golden baseline evaluation.")
    check = golden_mod.verify(ds, snap)
    from .export import shacl_report  # local import avoids a cycle
    conforms, text = shacl_report(ds, [snap])
    if not check["intact"]:
        return _finding(rule, FAIL, "Content hash does not match the recorded resolution.", hash=check)
    if not conforms:
        return _finding(rule, FAIL, "SHACL validation failed.", shacl=text)
    return _finding(rule, PASS, "Hash intact and SHACL shapes conform.", hash=check["recorded"])


def engine_swrl(ds: Dataset, rule: dict, ctx: dict) -> dict:
    """Run one approved SWRL rule in an isolated graph built from this configuration, the notices and the
    findings recorded so far in this run. Reports inferred facts; never writes them back."""
    from rdflib import Graph
    from . import export, swrl
    if rule.get("status") != "approved":
        return _finding(rule, NA, f"Rule status is {rule.get('status')}; only approved rules execute.")
    parsed = swrl.parse(rule["swrl"])
    ontology = Graph().parse(export.ONTOLOGY_FILE, format="turtle")
    problems = swrl.validate(parsed, swrl.vocabulary(ontology))
    if problems:
        return _finding(rule, UNKNOWN, "Rule failed validation: " + "; ".join(problems))
    snap = ctx.get("snapshot") or {"id": "assessed", "revision": 0, "status": "candidate", "resolved": ctx["resolved"],
                                   "content_hash": golden_mod.content_hash(ctx["resolved"])}
    graph = export.to_graph(ds, [snap], findings={snap["content_hash"]: ctx.get("findings_so_far", [])})
    # Chain: earlier approved SWRL rules run first so this rule can build on their conclusions.
    chain = [r for r in ds.rules["rules"] if r.get("engine") == "swrl" and r.get("status") == "approved"]
    chain = chain[:[r["id"] for r in chain].index(rule["id"]) + 1]
    result = swrl.run([swrl.parse(r["swrl"]) for r in chain], graph, ontology)
    short = lambda x: "a" if x.endswith("#type") else x.rsplit("/", 1)[-1]
    facts = [" ".join(short(x) for x in i["triple"]) for i in result["inferred"] if i["rule"] == len(chain) - 1]
    return _finding(rule, PASS, f"{len(facts)} fact(s) inferred" + (": " + "; ".join(facts[:4]) if facts else "."), inferred=facts)


ENGINES: dict[str, Callable[[Dataset, dict, dict], dict]] = {
    "swrl": engine_swrl,
    "solver": engine_solver, "source_approval": engine_source_approval, "material_declaration": engine_material_declaration,
    "notice_impact": engine_notice_impact, "qualification_scope": engine_qualification_scope, "golden_integrity": engine_golden_integrity,
}


def applies_via(ds: Dataset, rule: dict, platform: dict) -> list[str] | None:
    """Hierarchical applicability: the ontology class path from the platform class up to the rule's target class."""
    for target in rule.get("applies_to", ["Platform"]):
        if ds.is_a(platform["class"], target):
            path, current = [platform["class"]], platform["class"]
            while current != target:
                parents = [p for p in ds.class_parents(current) if ds.is_a(p, target)]
                if not parents:
                    break
                current = parents[0]
                path.append(current)
            return path
    return None


def stages(ds: Dataset) -> list[dict]:
    """Sequential stages from the registry; rules not listed in any stage run in a final stage."""
    declared = ds.rules.get("stages") or []
    listed = {r for s in declared for r in s["rules"]}
    rest = [r["id"] for r in ds.rules["rules"] if r["id"] not in listed]
    return declared + ([{"id": "S-other", "name": "Other rules", "rules": rest, "depends_on": []}] if rest else [])


def evaluate(ds: Dataset, ctx: dict) -> list[dict]:
    platform = ds.platform(ctx["resolved"]["platform"])
    index = ds.rule_index
    findings, stage_state, order = [], {}, 0
    for stage in stages(ds):
        blocked_by = [d for d in stage.get("depends_on", []) if stage_state.get(d) != "passed"]
        stage_findings = []
        for rule_id in stage["rules"]:
            rule = index[rule_id]
            order += 1
            via = applies_via(ds, rule, platform)
            if via is None:
                f = _finding(rule, NA, f"Rule targets {rule.get('applies_to')}; {platform['class']} is not a subclass.")
            elif blocked_by:
                f = _finding(rule, UNKNOWN, f"Not evaluated: depends on stage(s) {', '.join(blocked_by)} which did not pass.", skipped=True)
            elif rule["engine"] not in ENGINES:
                f = _finding(rule, UNKNOWN, f"Engine '{rule['engine']}' is not available (fail closed).")
            else:
                ctx["findings_so_far"] = findings + stage_findings
                f = ENGINES[rule["engine"]](ds, rule, ctx)
            f.update({"stage": stage["id"], "stage_name": stage.get("name", stage["id"]), "order": order, "applies_via": via})
            stage_findings.append(f)
        outcomes = {f["outcome"] for f in stage_findings}
        stage_state[stage["id"]] = ("blocked" if blocked_by else "failed" if FAIL in outcomes
                                    else "incomplete" if UNKNOWN in outcomes else "passed")
        findings.extend(stage_findings)
    ctx["stage_state"] = stage_state
    return findings


def recommend(ds: Dataset, findings: list[dict]) -> dict[str, Any]:
    policy = ds.rules["gate_policy"]
    by_rule = {f["rule"]: f for f in findings}
    mandatory = [by_rule[r] for r in policy["mandatory_rules"] if r in by_rule and by_rule[r]["outcome"] != NA]
    advisory = [by_rule[r] for r in policy["advisory_rules"] if r in by_rule and by_rule[r]["outcome"] != NA]
    outcomes = policy["outcomes"]
    blockers = [f["rule"] for f in mandatory if f["outcome"] == FAIL]
    unknowns = [f["rule"] for f in mandatory if f["outcome"] == UNKNOWN]
    if blockers:
        result = outcomes["any_mandatory_fail"]
    elif unknowns:
        result = outcomes["any_mandatory_unknown"]
    elif any(f["outcome"] != PASS for f in advisory):
        result = outcomes["any_advisory_not_pass"]
    else:
        result = outcomes["otherwise"]
    return {"gate": policy["id"], "gate_version": policy["version"], "stage": policy["stage"], "recommendation": result,
            "blockers": blockers, "insufficient_evidence": unknowns,
            "advisory": [f["rule"] for f in advisory if f["outcome"] != PASS], "authorization": policy["authorization"]}


def assess(ds: Dataset, *, platform_id: str, selection: list[str], market: str, evaluation_date: str,
           snapshot: dict | None = None) -> dict[str, Any]:
    resolved = snapshot["resolved"] if snapshot else golden_mod.resolve(ds, platform_id, selection, market)
    ctx = {"resolved": resolved, "evaluation_date": evaluation_date, "snapshot": snapshot}
    findings = evaluate(ds, ctx)
    return {"resolved": resolved, "content_hash": golden_mod.content_hash(resolved), "findings": findings,
            "stages": ctx["stage_state"], "recommendation": recommend(ds, findings)}
