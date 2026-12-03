"""Change intelligence Phase 2: graph impact, rules R01-R11 and supplier risk dimensions.

Deterministic and read-only. Every result says what it could not decide:
- a rule without the data it needs is UNKNOWN, never PASS;
- a rule that belongs to a later phase (scenarios, approvals, execution) is NOT_YET_APPLICABLE;
- a risk dimension without evidence is "No evidence", and stale evidence is marked stale;
- no combined risk score is published until weights are calibrated.
"""
from __future__ import annotations

from datetime import date
from typing import Any

PASS, FAIL, UNKNOWN, LATER = "PASS", "FAIL", "UNKNOWN", "NOT_YET_APPLICABLE"
MAX_DEPTH = 8
DIMENSIONS = ["financial", "delivery", "quality", "capacity", "single_source", "subtier_concentration", "pcn_eol",
              "engineering_readiness", "compliance", "geopolitical", "cybersecurity", "sustainability", "contractual"]
RULES = {
    "R01": "No release recommendation without resolved affected revisions and site scope",
    "R02": "Every allocation has a source bucket, quantity, UOM, action, rate/evidence and policy version",
    "R03": "No use-as-is or rework without engineering authorization and applicable qualification",
    "R04": "No cancellation of received or non-cancellable quantities; supplier liability captured",
    "R05": "Detect overlapping NPI change orders on a shared revision, BOM occurrence, site and effectivity interval",
    "R06": "A manual override needs actor, reason, time, constraint validation and cost recomputation, and invalidates prior approvals",
    "R07": "Stale MRP, a missing supplier response or inconsistent UOM blocks final approval",
    "R08": "Approval binds the exact plan hash; any change requires re-approval",
    "R09": "No execution before PLM release and effectivity; every action is reconciled",
    "R10": "Supplier risk evidence older than its freshness policy cannot support a sourcing decision",
    "R11": "Alternate sources need a qualification record valid for the part revision and site",
}


def _d(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


# ---------------------------------------------------------------- graph impact

def part_info(ds, data, definition: str, revision: str) -> dict[str, Any] | None:
    known = ds.definitions.get(definition)
    if known and known.get("revision") == revision:
        return {"id": definition, "revision": revision, "name": known.get("name"), "class": known.get("class"), "level": "component"}
    sub = next((p for p in data.get("subtier_parts", []) if p["id"] == definition and p["revision"] == revision), None)
    return {**sub, "level": "sub-tier"} if sub else None


def where_used(ds, data, definition: str, revision: str, as_of: str, limit: int = 50, offset: int = 0, max_depth: int = MAX_DEPTH) -> dict[str, Any]:
    """Every path from a part revision up through effective BOM occurrences to platform options and Golden baselines."""
    when = _d(as_of)
    parents: dict[tuple, list[dict]] = {}
    for occ in data.get("bom_occurrences", []):
        start, end = _d(occ["effective_from"]), _d(occ.get("effective_to"))
        if start and start > when or end and end <= when:
            continue
        parents.setdefault((occ["child"], occ["child_revision"]), []).append(occ)
    baselines_by_option: dict[str, list[dict]] = {}
    for baseline in ds.raw.get("golden_baselines", []):
        for option in baseline["selection"]:
            baselines_by_option.setdefault(option, []).append(baseline)
    paths: list[list[dict]] = []
    depth_limited = False

    def climb(node: tuple, trail: list[dict], depth: int):
        nonlocal depth_limited
        name = part_info(ds, data, *node)
        step = {"kind": "part", "id": node[0], "revision": node[1], "name": (name or {}).get("name")}
        trail = trail + [step]
        reached = False
        if ds.definitions.get(node[0], {}).get("revision") == node[1]:
            for platform in ds.raw["platforms"]:
                for domain in platform["domains"]:
                    for option in domain["options"]:
                        if option["definition"] != node[0]:
                            continue
                        reached = True
                        use = trail + [{"kind": "platform_option", "id": option["id"], "platform": platform["id"], "domain": domain["id"], "quantity": option["quantity"]}]
                        hits = baselines_by_option.get(option["id"], [])
                        for baseline in hits:
                            paths.append(use + [{"kind": "baseline", "id": baseline["id"], "revision": baseline["revision"], "market": baseline["market"]}])
                        if not hits:
                            paths.append(use)
        for occ in parents.get(node, []):
            if depth >= max_depth:
                depth_limited = True
                continue
            reached = True
            climb((occ["parent"], occ["parent_revision"]), trail[:-1] + [{**step, "via": occ["id"], "quantity_per_parent": occ["quantity"]}], depth + 1)
        if not reached and len(trail) > 1:
            paths.append(trail)

    if part_info(ds, data, definition, revision) is None:
        return {"part": None, "paths": [], "total": 0, "truncated": False, "complete": False,
                "missing": [f"{definition} revision {revision} is not in the product structure"]}
    climb((definition, revision), [], 0)
    paths.sort(key=lambda p: [s.get("id") for s in p])
    page = paths[offset: offset + limit]
    truncated = depth_limited or offset + limit < len(paths)
    return {"part": part_info(ds, data, definition, revision), "as_of": as_of, "max_depth": max_depth,
            "paths": page, "total": len(paths), "offset": offset, "limit": limit, "truncated": truncated,
            "complete": not depth_limited,
            "missing": ["The search reached the depth limit; more parents may exist."] if depth_limited else [],
            "platforms": sorted({s["platform"] for p in paths for s in p if s["kind"] == "platform_option"}),
            "baselines": sorted({s["id"] for p in paths for s in p if s["kind"] == "baseline"})}


# ---------------------------------------------------------------- supplier risk

def _single_source(ds, definition):
    approved = {s["supplier"] for s in ds.raw.get("source_approvals", []) if s["definition"] == definition and s["status"] == "approved"}
    return approved


def _subtier_shared(data, definition, revision):
    """Sub-tier parts of this part that other parts also depend on (one shared exposure each)."""
    children = [o for o in data.get("bom_occurrences", []) if o["parent"] == definition and o["parent_revision"] == revision and not o.get("effective_to")]
    shared = []
    for occ in children:
        users = sorted({o["parent"] for o in data["bom_occurrences"] if o["child"] == occ["child"] and o["child_revision"] == occ["child_revision"] and not o.get("effective_to")})
        if len(users) > 1:
            sub = next((p for p in data.get("subtier_parts", []) if p["id"] == occ["child"]), {})
            shared.append({"part": occ["child"], "revision": occ["child_revision"], "supplier": sub.get("supplier"), "shared_with": users})
    return shared


def time_to_survive(data, site_id: str, definition: str) -> dict[str, Any]:
    """Weeks the current revision covers full demand with no change, from the same balance inputs."""
    supply = next((s for s in data["supply"] if s["site"] == site_id and s["definition"] == definition), None)
    demand = next((d for d in data["demand"] if d["site"] == site_id and d["definition"] == definition), None)
    if supply is None or demand is None:
        return {"site": site_id, "weeks": None, "missing": ["no supply or demand data"]}
    if supply.get("wip") is None:
        return {"site": site_id, "weeks": None, "missing": ["no work-in-progress data from MES"]}
    from datetime import timedelta
    start = date.fromisoformat(data["buckets"]["start"]); length = data["buckets"]["length_days"]
    balance = supply["on_hand"] - supply.get("quality_hold", 0)
    for index, weekly in enumerate(demand["weekly"]):
        bucket_start, bucket_end = start + timedelta(days=index * length), start + timedelta(days=(index + 1) * length)
        balance += sum(po["quantity"] for po in supply["purchase_orders"] if po["status"] == "confirmed" and bucket_start <= date.fromisoformat(po["due"]) < bucket_end)
        balance -= weekly
        if balance < 0:
            return {"site": site_id, "weeks": index, "first_short_week": bucket_start.isoformat(), "missing": []}
    return {"site": site_id, "weeks": len(demand["weekly"]), "beyond_horizon": True, "missing": []}


def assess_risk(ds, data, events: list[dict], definition: str, revision: str, as_of: str, sites: list[str] | None = None,
                exposed: tuple[str, str] | None = None) -> dict[str, Any]:
    """Risk dimensions for each supplier of a part revision. `exposed` is the part whose supply must last (the old revision of a change)."""
    info = part_info(ds, data, definition, revision)
    if info is None:
        return {"part": None, "assessments": [], "complete": False, "missing": [f"{definition} revision {revision} is unknown"]}
    when = _d(as_of)
    policy = data.get("risk_policy", {})
    freshness = policy.get("freshness_days", {})
    if info["level"] == "sub-tier":
        suppliers = {info["supplier"]}
    else:
        suppliers = {s["supplier"] for s in ds.raw.get("source_approvals", []) if s["definition"] == definition} or {"(no source on record)"}
    approved = _single_source(ds, definition)
    shared = _subtier_shared(data, definition, revision)
    notices = [e for e in events if e.get("definition") == definition and e.get("revision") == revision and e.get("status") == "active"]
    exposed = exposed or (definition, revision)
    recovery = next((r for r in data.get("recovery", []) if (r["definition"], r["revision"]) in {exposed, (definition, revision)}), None)
    site_ids = sites or [s["id"] for s in data["sites"]]
    assessments = []
    for supplier in sorted(suppliers):
        dims = []
        for dimension in DIMENSIONS:
            entry = {"dimension": dimension}
            evidence = next((e for e in data.get("risk_evidence", []) if e["supplier"] == supplier and e["definition"] == definition
                             and e["revision"] == revision and e["dimension"] == dimension), None)
            if dimension == "single_source" and info["level"] == "component":
                entry.update(level="high" if len(approved) <= 1 else "low", confidence=1.0, evidence_at=as_of, owner="Product data",
                             basis=f"{len(approved)} approved source(s)" + (f": {', '.join(sorted(approved))}" if approved else ""))
            elif dimension == "subtier_concentration" and info["level"] == "component":
                entry.update(level="high" if shared else "low", confidence=0.9, evidence_at=as_of, owner="Product structure",
                             basis="; ".join(f"{s['part']} from {s['supplier']} is shared with {', '.join(x for x in s['shared_with'] if x != definition)}" for s in shared) or "No shared sub-tier parts",
                             shared=shared)
            elif dimension == "pcn_eol":
                own = [n for n in notices if n.get("supplier") == supplier]
                entry.update(level="high" if own else "low", confidence=1.0 if own else 0.6, evidence_at=max([n.get("effective_from") or as_of for n in own], default=as_of),
                             owner="Supplier notices", basis="; ".join(f"{n['id']} {n['kind']}" for n in own) or "No active notice")
            elif dimension == "engineering_readiness" and info["level"] == "component":
                quals = [q for q in data.get("site_qualifications", []) if q["definition"] == definition and q["revision"] == revision and q["supplier"] == supplier]
                approved_here = supplier in approved
                ready_sites = {q["site"] for q in quals if q["status"] == "valid" and (not q.get("valid_to") or _d(q["valid_to"]) >= when)}
                missing_sites = [s for s in site_ids if s not in ready_sites]
                level = "low" if approved_here and not missing_sites else "high" if not approved_here and missing_sites else "medium"
                entry.update(level=level, confidence=0.9, evidence_at=as_of, owner="Supplier quality",
                             basis=("Approved source" if approved_here else "Source approval pending") + (f"; not qualified for {', '.join(missing_sites)}" if missing_sites else "; qualified for all sites in scope"))
            elif evidence:
                age = (when - _d(evidence["evidence_at"])).days
                limit = freshness.get(dimension)
                entry.update(level=evidence["level"], confidence=evidence["confidence"], evidence_at=evidence["evidence_at"], owner=evidence["owner"],
                             basis=evidence["basis"], age_days=age, stale=bool(limit) and age > limit, freshness_days=limit)
            else:
                entry.update(level=None, basis="No evidence")
            entry["status"] = "no_evidence" if entry.get("level") is None else "stale" if entry.get("stale") else "current"
            dims.append(entry)
        assessments.append({"supplier": supplier, "part": definition, "revision": revision, "dimensions": dims})
    if info["level"] == "sub-tier":  # survival of every component built from this sub-tier part, one shared exposure
        components = sorted({o["parent"] for o in data.get("bom_occurrences", []) if o["child"] == definition and o["child_revision"] == revision and not o.get("effective_to")})
        survive = [{**time_to_survive(data, site, part), "part": part} for part in components for site in site_ids
                   if any(x["definition"] == part and x["site"] == site for x in data["demand"])]
    else:
        survive = [{**time_to_survive(data, site, exposed[0]), "part": exposed[0]} for site in site_ids]
    for row in survive:
        row["time_to_recover_weeks"] = recovery["weeks"] if recovery else None
        row["recovery_basis"] = recovery["basis"] if recovery else "No recovery estimate"
        row["gap_weeks"] = (recovery["weeks"] - row["weeks"]) if recovery and row["weeks"] is not None and not row.get("beyond_horizon") else None
    missing = [f"{a['supplier']}: no evidence for {d['dimension']}" for a in assessments for d in a["dimensions"] if d["status"] == "no_evidence"]
    missing += [f"{a['supplier']}: {d['dimension']} evidence is stale" for a in assessments for d in a["dimensions"] if d["status"] == "stale"]
    missing += [f"{row['part']} at {row['site']}: time to survive unknown ({', '.join(row['missing'])})" for row in survive if row["weeks"] is None]
    return {"part": info, "as_of": as_of, "assessments": assessments, "time_to_survive": survive,
            "combined_score": None, "score_note": policy.get("note"), "complete": not missing, "missing": missing}


# ---------------------------------------------------------------- rules

def _rule(rule_id: str, outcome: str, explanation: str, evidence: list[str] | None = None) -> dict[str, Any]:
    return {"rule": rule_id, "statement": RULES[rule_id], "outcome": outcome, "explanation": explanation, "evidence": evidence or []}


def _overlaps(a_from: str, a_to: str | None, b_from: str, b_to: str | None) -> bool:
    return (b_to is None or a_from < b_to) and (a_to is None or b_from < a_to)


def evaluate_rules(ds, data, resolution: dict[str, Any], as_of: str) -> dict[str, Any]:
    eco = resolution["change_order"]
    items = resolution["affected_items"]
    when = _d(as_of)
    results = []
    # R01: resolved revisions and site scope
    unresolved = [i["id"] for i in items if not (i["old"]["revision_matches_product_data"] or part_info(ds, data, i["old"]["definition"], i["old"]["revision"]))
                  or not (i["new"]["revision_matches_product_data"] or part_info(ds, data, i["new"]["definition"], i["new"]["revision"]))]
    no_sites = [i["id"] for i in items if not i["effectivity"] or any(e.get("missing") for e in i["effectivity"])]
    if unresolved or no_sites:
        results.append(_rule("R01", FAIL, "Some affected items are not fully resolved.", [f"{x}: revision not resolved" for x in unresolved] + [f"{x}: site scope missing" for x in no_sites]))
    else:
        results.append(_rule("R01", PASS, f"{len(items)} affected item(s) resolved with site scope."))
    results.append(_rule("R02", LATER, "Allocations are produced by the scenario solver (Phase 3)."))
    results.append(_rule("R03", LATER, "Use-as-is and rework dispositions are decided in scenarios (Phase 3)."))
    # R04: orders due after cutover must be checked for cancellability before any cancellation is proposed
    liabilities, blocked = [], []
    for item in items:
        for eff in item["effectivity"]:
            for po in (eff.get("balance") or {}).get("old_revision_orders_due_after_cutover", []):
                if po.get("cancellable_until") and _d(po["cancellable_until"]) >= when:
                    liabilities.append(f"{po['id']}: cancellable until {po['cancellable_until']}")
                else:
                    blocked.append(f"{po['id']}: not cancellable" + (f" (window closed {po['cancellable_until']})" if po.get("cancellable_until") else ""))
    if blocked:
        results.append(_rule("R04", FAIL, "Old-revision orders arrive after cutover and cannot be cancelled; the supplier liability must be captured.", blocked + liabilities))
    elif liabilities:
        results.append(_rule("R04", PASS, "Every old-revision order after cutover is still cancellable; windows are recorded.", liabilities))
    else:
        results.append(_rule("R04", PASS, "No old-revision orders arrive after cutover."))
    # R05: overlapping change orders on a shared revision, site and effectivity interval
    conflicts = []
    for other in data["change_orders"]:
        if other["id"] == eco["id"]:
            continue
        for mine in items:
            for theirs in other["affected_items"]:
                if (mine["old"]["definition"], mine["old"]["revision"]) != (theirs["old"]["definition"], theirs["old"]["revision"]):
                    continue
                for a in mine["effectivity"]:
                    for b in theirs["effectivity"]:
                        if a["site"] == b["site"] and _overlaps(a["from"], a.get("to"), b["from"], b.get("to")):
                            conflicts.append(f"{other['id']} ({other['state']}) also changes {mine['old']['definition']} rev {mine['old']['revision']} at {a['site']} from {b['from']}")
    results.append(_rule("R05", FAIL if conflicts else PASS, "Overlapping NPI change orders found; resolve before approval." if conflicts else "No overlapping NPI change orders.", conflicts))
    results.append(_rule("R06", LATER, "Manual overrides apply to scenarios (Phase 3)."))
    # R07: freshness of MRP and supply feeds, supplier responses, UOM consistency
    feeds = data.get("feeds", {})
    limits = feeds.get("freshness_days", {})
    problems, unknown = [], []
    for feed in ("mrp", "inventory", "purchase_orders"):
        stamp = feeds.get("as_of", {}).get(feed)
        if not stamp:
            unknown.append(f"{feed}: no timestamp")
        elif (when - _d(stamp)).days > limits.get(feed, 0):
            problems.append(f"{feed} is {(when - _d(stamp)).days} days old (limit {limits.get(feed)})")
    sites_in_scope = {e["site"] for i in items for e in i["effectivity"]}
    for site in sorted(sites_in_scope):
        stamp = (feeds.get("as_of", {}).get("mes_wip") or {}).get(site)
        if not stamp:
            unknown.append(f"MES work in progress for {site}: no data")
        elif (when - _d(stamp)).days > limits.get("mes_wip", 0):
            problems.append(f"MES work in progress for {site} is stale")
    subjects = {eco["id"], *eco.get("triggered_by", [])} if "triggered_by" in eco else {eco["id"], *[e["id"] for e in resolution.get("triggered_by", [])]}
    for response in data.get("supplier_responses", []):
        if response["subject"] in subjects and response["status"] == "awaiting":
            age = (when - _d(response["requested"])).days
            problems.append(f"{response['supplier']} has not responded ({age} days): {response['note']}")
    uoms = {(e.get("balance") or {}).get("uom") for i in items for e in i["effectivity"] if e.get("balance")}
    uoms.discard(None)
    if len(uoms) > 1:
        problems.append(f"Inconsistent units of measure: {', '.join(sorted(uoms))}")
    if problems:
        results.append(_rule("R07", FAIL, "Final approval is blocked until these are resolved.", problems + unknown))
    elif unknown:
        results.append(_rule("R07", UNKNOWN, "Freshness cannot be confirmed.", unknown))
    else:
        results.append(_rule("R07", PASS, "Planning and supply data are fresh, supplier responses received, units consistent."))
    results.append(_rule("R08", LATER, "Approvals bind a plan hash once scenarios exist (Phase 4)."))
    results.append(_rule("R09", LATER, "Execution follows PLM release and write-back (Phase 5)."))
    # R10 and R11 against the new revision's sources
    stale, unqual, unknown10 = [], [], []
    for item in items:
        if not item.get("stocked", True):
            continue
        new = item["new"]
        risk = item.get("risk") or {}
        for assessment in risk.get("assessments", []):
            for dim in assessment["dimensions"]:
                if dim["status"] == "stale":
                    stale.append(f"{assessment['supplier']} {new['definition']}: {dim['dimension']} evidence from {dim['evidence_at']} exceeds {dim['freshness_days']} days")
        if not risk:
            unknown10.append(f"{item['id']}: no risk assessment")
        for eff in item["effectivity"]:
            valid = [q for q in data.get("site_qualifications", []) if q["definition"] == new["definition"] and q["revision"] == new["revision"]
                     and q["site"] == eff["site"] and q["status"] == "valid" and (not q.get("valid_to") or _d(q["valid_to"]) >= when)]
            if not valid:
                unqual.append(f"{new['definition']} rev {new['revision']} has no valid qualification for {eff['site']}")
    results.append(_rule("R10", FAIL if stale else UNKNOWN if unknown10 else PASS,
                         "Stale risk evidence cannot support the sourcing decision." if stale else "Risk evidence is missing." if unknown10 else "Risk evidence for the new sources is within its freshness policy.", stale + unknown10))
    results.append(_rule("R11", FAIL if unqual else PASS, "The alternate source is not qualified for every site in scope." if unqual else "The alternate source is qualified for every site in scope.", unqual))
    counts = {o: sum(1 for r in results if r["outcome"] == o) for o in (PASS, FAIL, UNKNOWN, LATER)}
    return {"rules": results, "counts": counts,
            "release_recommendation": "BLOCKED" if counts[FAIL] or counts[UNKNOWN] or not resolution["complete"] else "READY_FOR_SCENARIOS",
            "note": "Rules R02, R03, R06, R08 and R09 apply once scenarios, approvals and execution exist."}
