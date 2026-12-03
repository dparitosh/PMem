"""Change intelligence Phase 3: disposition solver, cost ledger, scenarios, overrides and submissions.

Deterministic. For each stocked affected item and site it searches every candidate cutover week (bounded),
and for each week allocates the old revision's left-over stock and post-cutover orders to the cheapest
legal actions within their capacities (cancel, transfer, return, use-as-is or rework only when authorized,
scrap). With linear unit costs and capacities, cheapest-first allocation is optimal for a fixed week, so an
exhaustive search over weeks is OPTIMAL with gap 0. A bounded search reports FEASIBLE with a valid gap.

Money is Decimal, shown as 2-decimal strings with currency and rate version. An unknown cost stays unknown
and blocks submission. Stock already received is valued once (sunk cost is never counted twice).
"""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from . import change
from .change_analysis import _d

MAX_GAP = Decimal(os.environ.get("CI_MAX_OPTIMALITY_GAP", "0.02"))
CENT = Decimal("0.01")
ACTIONS = ("cancel", "transfer", "return", "use_as_is", "rework", "scrap")


def money(value: Decimal | None) -> str | None:
    return None if value is None else str(value.quantize(CENT, ROUND_HALF_UP))


def _policy(data):
    return data["cost_policy"]


def _item_cost(data, definition, revision):
    return _policy(data)["items"].get(f"{definition}@{revision}")


def candidate_dates(data, as_of: str) -> list[str]:
    start = date.fromisoformat(data["buckets"]["start"])
    days = data["buckets"]["length_days"]
    return [d.isoformat() for d in (start + timedelta(days=i * days) for i in range(data["buckets"]["count"])) if d.isoformat() >= as_of]


def _qualified(data, definition, revision, site, cutover):
    return any(q["definition"] == definition and q["revision"] == revision and q["site"] == site and q["status"] == "valid"
               and (not q.get("valid_to") or q["valid_to"] >= cutover) for q in data.get("site_qualifications", []))


# ---------------------------------------------------------------- one site, one cutover

def evaluate_site(data, site: dict, item: dict, cutover: str, as_of: str, transfer_capacity: dict[str, int] | None = None,
                  manual: list[dict] | None = None) -> dict[str, Any]:
    old, new = item["old"], item["new"]
    policy = _policy(data)
    uom = "EA"
    result: dict[str, Any] = {"site": site["id"], "item": item["id"], "old": f"{old['definition']}@{old['revision']}",
                              "new": f"{new['definition']}@{new['revision']}", "cutover": cutover, "uom": uom,
                              "violations": [], "unknowns": [], "notes": [], "allocations": [], "ledger": []}
    if cutover < as_of:
        result["violations"].append(f"Cutover {cutover} is in the past (as of {as_of}).")
    if not _qualified(data, new["definition"], new["revision"], site["id"], cutover):
        result["violations"].append(f"{new['definition']} rev {new['revision']} has no valid qualification for {site['id']} on {cutover} (R11).")
    balance = change.site_balance(data, site, old["definition"], new["definition"], cutover)
    result["balance_complete"] = balance["complete"]
    result["unknowns"] += [f"{site['id']}: {m}" for m in balance["missing"]]
    old_cost, new_cost = _item_cost(data, old["definition"], old["revision"]), _item_cost(data, new["definition"], new["revision"])
    if not old_cost or not new_cost:
        result["unknowns"].append("No standard cost for the old or new revision.")
    supply = change._supply(data, site["id"], old["definition"]) or {}
    usable = supply.get("on_hand", 0) - supply.get("quality_hold", 0)
    rows = balance["buckets"]
    before = [r for r in rows if r["bucket_start"] < cutover or r["cutover_in_bucket"]]
    receipts_before = sum(r["old_receipts"] for r in before)
    consumed = sum(r["old_demand"] or 0 for r in rows)
    residual = usable + receipts_before - consumed
    old_shortage = max(0, -residual)
    residual = max(0, residual)
    result["quantities"] = {"usable_on_hand": usable, "receipts_before_cutover": receipts_before, "consumed_before_cutover": consumed,
                            "left_at_cutover": residual, "old_revision_short_before_cutover": old_shortage}
    # Orders for the old revision that arrive after cutover: cancel when allowed and cheaper, else receive.
    pool = [{"bucket": f"on-hand at cutover ({site['id']})", "quantity": residual, "kind": "stock"}] if residual else []
    open_orders = []
    for po in supply.get("purchase_orders") or []:
        if po["due"] < cutover or po["status"] != "confirmed":
            if po["due"] >= cutover and po["status"] != "confirmed":
                result["notes"].append(f"{po['id']}/{po['line']} is not confirmed and is not counted.")
            continue
        open_orders.append(po)
    lines = result["ledger"]
    unit_old = Decimal(old_cost["unit_cost"]) if old_cost else None
    rates = {}
    if old_cost:
        rates["scrap"] = unit_old - Decimal(old_cost.get("scrap_recovery", "0"))
        if old_cost.get("return"):
            rates["return"] = unit_old * Decimal(old_cost["return"]["restocking_rate"])
        if old_cost.get("rework"):
            rates["rework"] = Decimal(old_cost["rework"]["unit_cost"])
        if old_cost.get("use_as_is_authorized"):
            rates["use_as_is"] = Decimal("0")
    other = [s for s in data["sites"] if s["id"] != site["id"]]
    for target in other:
        key = f"{site['id']}>{target['id']}"
        if key in policy.get("transfer_per_unit", {}):
            rates[f"transfer:{target['id']}"] = Decimal(policy["transfer_per_unit"][key])
    capacity = {"return": (old_cost or {}).get("return", {}).get("allowed_quantity", 0) if old_cost else 0}
    for target in other:
        cap = (transfer_capacity or {}).get(target["id"])
        capacity[f"transfer:{target['id']}"] = cap or 0
        if cap is None:
            result["notes"].append(f"Transfer to {target['id']} not used: its old-revision need is unknown.")
    cheapest_disposal = min((r for k, r in rates.items() if k != "use_as_is" or old_cost.get("use_as_is_authorized")), default=None)
    fee_rate = Decimal(policy["cancellation_fee_rate"])
    for po in open_orders:
        window_open = bool(po.get("cancellable_until")) and po["cancellable_until"] >= as_of
        fee = unit_old * fee_rate if unit_old is not None else None
        if window_open and fee is not None and (cheapest_disposal is None or fee <= cheapest_disposal):
            result["allocations"].append({"site": site["id"], "item_revision": result["old"], "bucket": f"{po['id']}/{po['line']}", "action": "cancel",
                                          "quantity": po["quantity"], "uom": uom, "unit_rate": money(fee), "evidence": f"Cancellable until {po['cancellable_until']}",
                                          "policy_version": policy["policy_version"]})
        else:
            pool.append({"bucket": f"{po['id']}/{po['line']} (received)", "quantity": po["quantity"], "kind": "order"})
            if not window_open:
                result["notes"].append(f"{po['id']}/{po['line']} can no longer be cancelled; it is received and dispositioned (R04).")
    # Disposition of the pool, cheapest first within capacity, unless the analyst supplied allocations.
    if manual is not None:
        result["allocations"] += manual
    else:
        order = sorted((r, k) for k, r in rates.items())
        for entry in pool:
            remaining = entry["quantity"]
            for rate, key in order:
                if remaining <= 0:
                    break
                action = key.split(":")[0]
                cap = capacity.get(key, None) if key in capacity else None
                take = remaining if cap is None else min(remaining, cap)
                if take <= 0:
                    continue
                if cap is not None:
                    capacity[key] = cap - take
                result["allocations"].append({"site": site["id"], "item_revision": result["old"], "bucket": entry["bucket"], "action": action,
                                              **({"to_site": key.split(":")[1]} if action == "transfer" else {}),
                                              "quantity": take, "uom": uom, "unit_rate": money(rate), "evidence": (old_cost or {}).get("source"),
                                              "policy_version": policy["policy_version"]})
                remaining -= take
            if remaining > 0:
                result["unknowns"].append(f"{remaining} units of {entry['bucket']} have no disposition with a known cost.")
    result["pool"] = pool
    # Ledger.
    def add(category, quantity, rate, basis):
        amount = None if rate is None else (Decimal(quantity) * rate)
        lines.append({"category": category, "quantity": quantity, "unit_rate": money(rate), "amount": money(amount), "basis": basis})
    for alloc in result["allocations"]:
        add({"cancel": "cancellation liability", "transfer": "return/transfer", "return": "return/transfer", "scrap": "scrap net of recovery",
             "rework": "rework", "use_as_is": "use-as-is"}[alloc["action"]], alloc["quantity"],
            None if alloc.get("unit_rate") is None else Decimal(alloc["unit_rate"]), f"{alloc['action']} {alloc['bucket']}")
    hold_units = sum(max(0, r["old_balance"]) for r in before)
    add("holding", hold_units, Decimal(policy["holding_per_unit_week"]), "Old-revision unit-weeks held until cutover")
    new_units = sum(r["new_demand"] or 0 for r in rows)
    add("incremental replacement", new_units, (Decimal(new_cost["unit_cost"]) - unit_old) if new_cost and unit_old is not None else None,
        "New-revision units in horizon × price difference")
    short_weeks = sum(-min(0, r["new_balance"]) for r in rows) + sum(-min(0, r["old_balance"]) for r in before)
    penalty = policy.get("shortage_penalty", {})
    rate = Decimal(penalty["per_unit_week"]) if penalty.get("approved") else None
    if short_weeks and rate is None:
        result["unknowns"].append("Shortage occurs but no approved shortage penalty exists.")
    add("approved shortage/delay penalty", short_weeks, rate if short_weeks else Decimal("0"), f"Unit-weeks short ({penalty.get('version', 'no policy')})")
    result["shortage_unit_weeks"] = short_weeks
    known = all(line["amount"] is not None for line in lines) and not result["unknowns"]
    total = sum((Decimal(line["amount"]) for line in lines if line["amount"] is not None), Decimal("0"))
    result["cost_total"] = money(total) if known else None
    result["cost_known"] = known
    # Conservation: every old-revision unit is consumed, allocated once, or counted as shortage.
    allocated = sum(a["quantity"] for a in result["allocations"] if a["action"] != "cancel")
    pool_total = sum(e["quantity"] for e in pool)
    result["conservation"] = {"available": usable + receipts_before + sum(e["quantity"] for e in pool if e["kind"] == "order"),
                              "consumed": consumed - old_shortage, "dispositioned": allocated, "pool": pool_total,
                              "balanced": allocated == pool_total and all(a["quantity"] >= 0 for a in result["allocations"])}
    result["feasible"] = not result["violations"]
    return result


# ---------------------------------------------------------------- scenarios

def _incremental_bound(data, site, item, cutover):
    """A valid lower bound on a week's cost: only the price-difference term, which every plan for that week pays."""
    demand = next((d for d in data["demand"] if d["site"] == site["id"] and d["definition"] == item["old"]["definition"]), None)
    old, new = _item_cost(data, item["old"]["definition"], item["old"]["revision"]), _item_cost(data, item["new"]["definition"], item["new"]["revision"])
    if not demand or not old or not new:
        return Decimal("0")
    start = date.fromisoformat(data["buckets"]["start"])
    units = sum(w for i, w in enumerate(demand["weekly"]) if (start + timedelta(days=7 * (i + 1))).isoformat() > cutover)
    return max(Decimal("0"), Decimal(units) * (Decimal(new["unit_cost"]) - Decimal(old["unit_cost"])))


def _transfer_capacity(data, item, site_id, as_of):
    """Old-revision units another site is short of before its own fixed cutover; None when unknown."""
    caps = {}
    for eff in item["effectivity"]:
        if eff["site"] == site_id:
            continue
        site = next(s for s in data["sites"] if s["id"] == eff["site"])
        bal = change.site_balance(data, site, item["old"]["definition"], item["new"]["definition"], eff["from"])
        caps[eff["site"]] = None if not bal["complete"] else abs(bal["old_revision_shortage_before_cutover"] or 0)
    return caps


def solve_site(data, site, item, as_of, kind: str, fixed: str, max_evaluations: int | None = None) -> dict[str, Any]:
    caps = _transfer_capacity(data, item, site["id"], as_of)
    dates = candidate_dates(data, as_of)
    if kind == "fixed-date":
        plan = evaluate_site(data, site, item, fixed, as_of, caps)
        return {"plan": plan, "solver_status": "OPTIMAL" if plan["feasible"] else "INFEASIBLE", "optimality_gap": "0.0000" if plan["feasible"] else None, "evaluated": 1, "candidates": 1}
    ordered = sorted(dates, key=lambda d: (abs((date.fromisoformat(d) - date.fromisoformat(fixed)).days), d))
    budget = len(ordered) if max_evaluations is None else max(0, min(max_evaluations, len(ordered)))
    evaluated = [evaluate_site(data, site, item, d, as_of, caps) for d in ordered[:budget]]
    feasible = [p for p in evaluated if p["feasible"]]
    if not feasible:
        violated = sorted({v for p in evaluated for v in p["violations"]})
        status = "TIMEOUT_NO_SOLUTION" if budget < len(ordered) else "INFEASIBLE"
        return {"plan": None, "solver_status": status, "optimality_gap": None, "evaluated": budget, "candidates": len(ordered), "violated_constraints": violated}
    if kind == "immediate":
        choice = min(feasible, key=lambda p: p["cutover"])
    elif kind == "use-up":
        no_short = [p for p in feasible if p["quantities"]["old_revision_short_before_cutover"] == 0]
        choice = max(no_short or feasible, key=lambda p: (p["cutover"] if no_short else "", -p["quantities"]["left_at_cutover"]))
    else:  # optimized: lowest known cost, then earliest
        known = [p for p in feasible if p["cost_known"]]
        choice = min(known, key=lambda p: (Decimal(p["cost_total"]), p["cutover"])) if known else feasible[0]
    gap = Decimal("0")
    if kind == "optimized" and budget < len(ordered) and choice["cost_known"]:
        best = Decimal(choice["cost_total"])
        bound = min([best] + [_incremental_bound(data, site, item, d) for d in ordered[budget:]])
        gap = (best - bound) / best if best else Decimal("0")
    status = "OPTIMAL" if gap == 0 else "FEASIBLE"
    pareto = []
    if kind == "optimized":
        known = [p for p in feasible if p["cost_known"]]
        for p in known:
            dominated = any(Decimal(q["cost_total"]) <= Decimal(p["cost_total"]) and q["cutover"] <= p["cutover"] and q["shortage_unit_weeks"] <= p["shortage_unit_weeks"]
                            and (q["cost_total"], q["cutover"], q["shortage_unit_weeks"]) != (p["cost_total"], p["cutover"], p["shortage_unit_weeks"]) for q in known)
            if not dominated:
                pareto.append({"cutover": p["cutover"], "cost_total": p["cost_total"], "shortage_unit_weeks": p["shortage_unit_weeks"]})
    return {"plan": choice, "solver_status": status, "optimality_gap": str(gap.quantize(Decimal("0.0001"))), "evaluated": budget,
            "candidates": len(ordered), "pareto": sorted(pareto, key=lambda x: x["cutover"])}


STATUS_ORDER = ["TIMEOUT_NO_SOLUTION", "INFEASIBLE", "FEASIBLE", "OPTIMAL"]


def build_scenario(ds, data, eco: dict, kind: str, sites: list[str] | None, as_of: str, max_evaluations: int | None = None) -> dict[str, Any]:
    not_stocked = set(data.get("not_stocked_classes", []))
    site_map = {s["id"]: s for s in data["sites"]}
    entries, statuses, gaps = [], [], []
    for item in eco["affected_items"]:
        if ds.definitions.get(item["old"]["definition"], {}).get("class") in not_stocked:
            continue
        for eff in item["effectivity"]:
            if sites and eff["site"] not in sites:
                continue
            solved = solve_site(data, site_map[eff["site"]], item, as_of, kind, eff["from"], max_evaluations)
            entries.append({"item": item["id"], "site": eff["site"], "fixed_effectivity": eff["from"], **solved})
            statuses.append(solved["solver_status"])
            if solved["optimality_gap"] is not None:
                gaps.append(Decimal(solved["optimality_gap"]))
    status = min(statuses, key=STATUS_ORDER.index) if statuses else "INFEASIBLE"
    plans = [e["plan"] for e in entries if e["plan"]]
    known = len(plans) == len(entries) and all(p["cost_known"] for p in plans)
    total = sum((Decimal(p["cost_total"]) for p in plans if p["cost_known"]), Decimal("0"))
    return {"kind": kind, "solver_status": status, "optimality_gap": str(max(gaps)) if gaps else None,
            "cost_total": {"amount": money(total) if known else None, "currency": _policy(data)["currency"], "rate_version": _policy(data)["rate_version"]},
            "cost_known": known, "entries": entries,
            "unknowns": sorted({u for p in plans for u in p["unknowns"]}),
            "violated_constraints": sorted({v for e in entries for v in (e.get("violated_constraints") or (e["plan"] or {}).get("violations") or [])}),
            "effectivity_by_site": {e["site"]: e["plan"]["cutover"] for e in entries if e["plan"]}}


# ---------------------------------------------------------------- rules on scenarios, plan hash

def scenario_rules(data, scenario: dict) -> list[dict[str, Any]]:
    from .change_analysis import RULES
    allocations = [a for e in scenario["entries"] if e["plan"] for a in e["plan"]["allocations"]]
    required = ("bucket", "quantity", "uom", "action", "unit_rate", "evidence", "policy_version")
    incomplete = [f"{a['site']} {a['bucket']} {a['action']}: missing {', '.join(k for k in required if a.get(k) in (None, ''))}"
                  for a in allocations if any(a.get(k) in (None, '') for k in required)]
    out = [{"rule": "R02", "statement": RULES["R02"], "outcome": "FAIL" if incomplete else "PASS",
            "explanation": "Some allocations lack required fields." if incomplete else f"{len(allocations)} allocation(s) complete.", "evidence": incomplete}]
    restricted = [f"{a['site']} {a['bucket']}: {a['action']} without engineering authorization" for a in allocations
                  if a["action"] in ("use_as_is", "rework") and not (_item_cost(data, *a["item_revision"].split("@")) or {}).get("use_as_is_authorized" if a["action"] == "use_as_is" else "rework")]
    out.append({"rule": "R03", "statement": RULES["R03"], "outcome": "FAIL" if restricted else "PASS",
                "explanation": "Restricted dispositions lack authorization." if restricted else "No unauthorized use-as-is or rework.", "evidence": restricted})
    bad = [f"version {o['version']}: missing {', '.join(k for k in ('actor', 'reason', 'at') if not o.get(k))}" for o in scenario.get("overrides", [])
           if not all(o.get(k) for k in ("actor", "reason", "at")) or not o.get("validated") or not o.get("recomputed")]
    out.append({"rule": "R06", "statement": RULES["R06"], "outcome": "FAIL" if bad else "PASS",
                "explanation": "An override is not fully recorded." if bad else (f"{len(scenario.get('overrides', []))} override(s) recorded, validated and recomputed; earlier submissions invalidated." if scenario.get("overrides") else "No manual overrides."),
                "evidence": bad})
    return out


def canonical_plan(eco: dict, scenario: dict, data: dict) -> dict[str, Any]:
    allocations = sorted(({"site": a["site"], "item_revision": a["item_revision"], "bucket": a["bucket"], "action": a["action"],
                           "quantity": str(a["quantity"]), "uom": a["uom"]} for e in scenario["entries"] if e["plan"] for a in e["plan"]["allocations"]),
                         key=lambda a: (a["site"], a["item_revision"], a["bucket"], a["action"]))
    return {"schema": "ci.plan/1", "eco_uri": eco["uri"], "risk_event_ids": sorted(eco.get("triggered_by", [])),
            "baseline": {"snapshot_id": data["dataset"]["id"] + "@" + data["dataset"]["version"], "source_etags": {}, "mrp_snapshot_at": data.get("feeds", {}).get("as_of", {}).get("mrp")},
            "scenario": {"id": scenario["id"], "version": scenario["version"], "solver_status": scenario["solver_status"], "optimality_gap": scenario["optimality_gap"]},
            "effectivity_by_site": scenario["effectivity_by_site"], "allocations": allocations,
            "cost_total": scenario["cost_total"], "rules_version": "R01-R11/1", "policy_version": data["cost_policy"]["policy_version"]}


def plan_hash(document: dict) -> str:
    return hashlib.sha256(json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- persistence and commands

def _eco(data, eco_id):
    eco = next((c for c in data["change_orders"] if c["id"] == eco_id), None)
    if eco is None:
        raise LookupError(f"Unknown NPI change order: {eco_id}")
    return eco


def _store(scenario):
    state = change._state()
    state.setdefault("scenarios", [])
    state["scenarios"] = [s for s in state["scenarios"] if not (s["id"] == scenario["id"] and s["version"] == scenario["version"])] + [scenario]
    state["scenarios"] = state["scenarios"][-300:]
    change._save(state)


def get_scenario(scenario_id: str, version: int | None = None) -> dict[str, Any]:
    versions = [s for s in change._state().get("scenarios", []) if s["id"] == scenario_id]
    if not versions:
        raise LookupError(f"Unknown scenario: {scenario_id}")
    if version is None:
        return max(versions, key=lambda s: s["version"])
    match = next((s for s in versions if s["version"] == version), None)
    if match is None:
        raise LookupError(f"Unknown version {version} of {scenario_id}")
    return match


def solve(ds, run: dict, kinds: list[str], max_evaluations: int | None, actor: str) -> list[dict[str, Any]]:
    data = change.load_data()
    eco_id = run["subject"].get("change_order")
    if not eco_id:
        raise ValueError("Scenarios are solved for an NPI change order run.")
    eco = _eco(data, eco_id)
    as_of = data["dataset"]["as_of"]
    out = []
    for kind in kinds:
        scenario = build_scenario(ds, data, eco, kind, run.get("sites") or None, as_of, max_evaluations)
        scenario.update(id="SC-" + uuid.uuid4().hex[:10], version=1, run=run["id"], change_order=eco_id, created_at=change._now(),
                        created_by=actor, overrides=[], submissions=[])
        scenario["rules"] = scenario_rules(data, scenario)
        _store(scenario)
        out.append(scenario)
    return out


def override(ds, scenario_id: str, base_version: int, actor: str, reason: str, changes: list[dict]) -> dict[str, Any]:
    current = get_scenario(scenario_id)
    if current["version"] != base_version:
        raise ValueError(f"Scenario is at version {current['version']}; reload before overriding (stale version {base_version}).")
    data = change.load_data()
    eco = _eco(data, current["change_order"])
    as_of = data["dataset"]["as_of"]
    site_map = {s["id"]: s for s in data["sites"]}
    items = {i["id"]: i for i in eco["affected_items"]}
    entries = [dict(e) for e in current["entries"]]
    for edit in changes:
        entry = next((e for e in entries if e["site"] == edit["site"] and e["item"] == edit.get("item", e["item"])), None)
        if entry is None:
            raise ValueError(f"{edit['site']} is not in this scenario.")
        item = items[entry["item"]]
        cutover = edit.get("cutover") or (entry["plan"] or {}).get("cutover") or entry["fixed_effectivity"]
        manual = None
        if edit.get("allocations") is not None:
            probe = evaluate_site(data, site_map[entry["site"]], item, cutover, as_of, _transfer_capacity(data, item, entry["site"], as_of))
            pool = {p["bucket"]: p["quantity"] for p in probe["pool"]}
            manual, totals = [], {}
            old_cost = _item_cost(data, item["old"]["definition"], item["old"]["revision"]) or {}
            for alloc in edit["allocations"]:
                if alloc["action"] not in ACTIONS or alloc["action"] == "cancel":
                    raise ValueError(f"Action {alloc['action']} cannot be set by override.")
                if alloc["bucket"] not in pool:
                    raise ValueError(f"Unknown bucket {alloc['bucket']}; choose one of {sorted(pool)}.")
                if int(alloc["quantity"]) < 0:
                    raise ValueError("Quantities cannot be negative.")
                if alloc["action"] == "use_as_is" and not old_cost.get("use_as_is_authorized"):
                    raise ValueError("Use-as-is needs engineering authorization (R03).")
                if alloc["action"] == "rework" and not old_cost.get("rework"):
                    raise ValueError("No authorized rework process exists for this part (R03).")
                totals[alloc["bucket"]] = totals.get(alloc["bucket"], 0) + int(alloc["quantity"])
                rate = {a["action"]: a["unit_rate"] for a in probe["allocations"]}
                unit = Decimal(old_cost["unit_cost"])
                rates = {"scrap": unit - Decimal(old_cost.get("scrap_recovery", "0")),
                         "return": unit * Decimal(old_cost["return"]["restocking_rate"]) if old_cost.get("return") else None}
                if alloc["action"] == "return" and old_cost.get("return") and sum(int(a["quantity"]) for a in edit["allocations"] if a["action"] == "return") > old_cost["return"]["allowed_quantity"]:
                    raise ValueError(f"Return exceeds the allowed {old_cost['return']['allowed_quantity']} units.")
                manual.append({"site": entry["site"], "item_revision": f"{item['old']['definition']}@{item['old']['revision']}", "bucket": alloc["bucket"],
                               "action": alloc["action"], "quantity": int(alloc["quantity"]), "uom": "EA",
                               "unit_rate": money(rates.get(alloc["action"])) if rates.get(alloc["action"]) is not None else rate.get(alloc["action"]),
                               "evidence": f"Analyst override: {reason}", "policy_version": data["cost_policy"]["policy_version"]})
            for bucket, quantity in pool.items():
                if totals.get(bucket, 0) != quantity:
                    raise ValueError(f"Allocations for {bucket} must total {quantity} (got {totals.get(bucket, 0)}).")
        plan = evaluate_site(data, site_map[entry["site"]], item, cutover, as_of, _transfer_capacity(data, item, entry["site"], as_of), manual)
        entry.update(plan=plan, solver_status="OPTIMAL" if plan["feasible"] else "INFEASIBLE", optimality_gap="0" if plan["feasible"] else None,
                     analyst_defined=True)
    plans = [e["plan"] for e in entries if e["plan"]]
    known = len(plans) == len(entries) and all(p["cost_known"] for p in plans)
    total = sum((Decimal(p["cost_total"]) for p in plans if p["cost_known"]), Decimal("0"))
    statuses = [e["solver_status"] for e in entries]
    gaps = [Decimal(e["optimality_gap"]) for e in entries if e["optimality_gap"] is not None]
    record = {"version": current["version"] + 1, "actor": actor, "reason": reason, "at": change._now(), "changes": changes,
              "validated": True, "recomputed": True, "invalidated_submissions": [s["plan_hash"] for s in current.get("submissions", []) if s["status"] in ("submitted", "approved")]}
    updated = {**current, "version": current["version"] + 1, "kind": "analyst-defined", "entries": entries,
               "solver_status": min(statuses, key=STATUS_ORDER.index), "optimality_gap": str(max(gaps)) if gaps else None,
               "cost_total": {**current["cost_total"], "amount": money(total) if known else None}, "cost_known": known,
               "unknowns": sorted({u for p in plans for u in p["unknowns"]}),
               "violated_constraints": sorted({v for p in plans for v in p["violations"]}),
               "effectivity_by_site": {e["site"]: e["plan"]["cutover"] for e in entries if e["plan"]},
               "overrides": current.get("overrides", []) + [record],
               "submissions": [{**s, "status": "invalidated", "invalidated": {"at": change._now(), "reason": f"override to version {current['version'] + 1}"}}
                               if s["status"] in ("submitted", "approved") else s for s in current.get("submissions", [])],
               "created_at": change._now(), "created_by": actor}
    updated["rules"] = scenario_rules(data, updated)
    _store(updated)
    return updated


def submit(scenario_id: str, version: int, actor: str, acknowledge_gap: bool) -> dict[str, Any]:
    scenario = get_scenario(scenario_id)
    if scenario["version"] != version:
        raise ValueError(f"Scenario is at version {scenario['version']}; submit the current version.")
    blockers = []
    if scenario["solver_status"] in ("INFEASIBLE", "TIMEOUT_NO_SOLUTION"):
        blockers.append(f"Solver status {scenario['solver_status']} cannot be submitted.")
    if scenario["solver_status"] == "FEASIBLE":
        gap = Decimal(scenario["optimality_gap"] or "1")
        if gap > MAX_GAP:
            blockers.append(f"Optimality gap {gap:.2%} exceeds the {MAX_GAP:.0%} limit.")
        elif not acknowledge_gap:
            blockers.append(f"Acknowledge the {gap:.2%} optimality gap before submitting.")
    if not scenario["cost_known"]:
        blockers.append("Some costs are unknown; unknown costs block submission.")
    if scenario["violated_constraints"]:
        blockers.append("Constraints are violated.")
    blockers += [f"{r['rule']}: {r['explanation']}" for r in scenario["rules"] if r["outcome"] != "PASS"]
    if blockers:
        raise PermissionError("; ".join(blockers))
    data = change.load_data()
    document = canonical_plan(_eco(data, scenario["change_order"]), scenario, data)
    submission = {"plan_hash": plan_hash(document), "canonical": document, "submitted_by": actor, "at": change._now(), "version": version,
                  "status": "submitted", "gap_acknowledged": bool(acknowledge_gap and scenario["solver_status"] == "FEASIBLE")}
    scenario["submissions"] = scenario.get("submissions", []) + [submission]
    _store(scenario)
    return submission
