"""Change intelligence Phase 1: read-only intake and resolution of change orders and supplier notices.

Resolves an engineering change order (ECO) or a supplier notice to its versioned affected items,
where-used, affected Golden baselines and a time-phased material balance per site.

Principles kept here:
- Source systems own the facts; this only reads them. Nothing is written back.
- Deterministic calculation; no language model is involved.
- Unknown is never zero: a missing feed is reported as missing and the result is marked incomplete.
- WIP that has already consumed the component is not counted again as component supply.
- A cutover takes effect at 00:00 site-local on the effectivity date.
"""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from . import change_analysis as analysis
from . import impact
from .model import MODULE_ROOT, Dataset

DATA_FILE = MODULE_ROOT / "synthetic" / "change-and-supply.json"
REPO = MODULE_ROOT.parents[2]
STORE = Path(os.environ.get("COEM_CHANGE_STATE", REPO / "data" / "computer-oem-npi" / "change-intake.json"))
EVENT_KINDS = {"DiscontinuationNotice", "ProductChangeNotice", "SupplyDisruption"}


def load_data() -> dict[str, Any]:
    return json.loads(DATA_FILE.read_text(encoding="utf-8"))


def _state() -> dict[str, Any]:
    if STORE.is_file():
        return json.loads(STORE.read_text(encoding="utf-8"))
    return {"events": [], "runs": []}


def _save(state: dict[str, Any]) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    tmp.replace(STORE)


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------- intake

def event_key(event: dict[str, Any]) -> str:
    """Duplicate notices from the same supplier about the same revision and date are one event."""
    return _hash([event.get(k) for k in ("kind", "supplier", "definition", "revision", "effective_from")])[:24]


def list_events(ds: Dataset) -> list[dict[str, Any]]:
    known = [{**n, "source": "portfolio", "key": event_key(n), "received_at": None} for n in ds.raw.get("notices", [])]
    known += [{**n, "source": "change-data", "key": event_key(n), "received_at": None} for n in load_data().get("notices", [])]
    seen = {e["key"] for e in known}
    return known + [e for e in _state()["events"] if e["key"] not in seen]


def ingest_event(ds: Dataset, event: dict[str, Any], received_by: str) -> tuple[dict[str, Any], bool]:
    """Record a supplier risk event once. Returns (record, created)."""
    if event.get("kind") not in EVENT_KINDS:
        raise ValueError(f"kind must be one of {sorted(EVENT_KINDS)}")
    key = event_key(event)
    existing = next((e for e in list_events(ds) if e["key"] == key), None)
    if existing:
        return existing, False
    resolved = analysis.part_info(ds, load_data(), event.get("definition", ""), event.get("revision", "")) is not None
    record = {"id": "RE-" + uuid.uuid4().hex[:8], "key": key, "source": "intake", "received_at": _now(), "received_by": received_by,
              **{k: event.get(k) for k in ("kind", "supplier", "definition", "revision", "effective_from", "last_time_buy", "summary")},
              "status": "active" if resolved else "unresolved",
              "resolution": None if resolved else "The notice names a part revision that is not in the product data; it cannot be assessed until it is mapped."}
    state = _state()
    state["events"].append(record)
    _save(state)
    return record, True


# ---------------------------------------------------------------- material balance

def _buckets(data: dict[str, Any]) -> list[tuple[date, date]]:
    cfg = data["buckets"]
    start = date.fromisoformat(cfg["start"])
    length = timedelta(days=cfg["length_days"])
    return [(start + i * length, start + (i + 1) * length) for i in range(cfg["count"])]


def _cutover(site: dict[str, Any], day: str) -> str:
    return datetime.combine(date.fromisoformat(day), time(0, 0), ZoneInfo(site["time_zone"])).isoformat()


def _supply(data, site_id, definition):
    return next((s for s in data["supply"] if s["site"] == site_id and s["definition"] == definition), None)


def _receipts(record, start, end, missing, label):
    if record is None:
        missing.append(f"{label}: no inventory or order data")
        return 0, []
    unconfirmed = []
    total = 0
    for po in record.get("purchase_orders") or []:
        due = date.fromisoformat(po["due"])
        if start <= due < end:
            if po["status"] == "confirmed":
                total += po["quantity"]
            else:
                unconfirmed.append(f"{po['id']}/{po['line']}")
    return total, unconfirmed


def site_balance(data: dict[str, Any], site: dict[str, Any], old: str, new: str, cutover_day: str) -> dict[str, Any]:
    """Weekly projected balance of the old and new revision across a cutover at one site."""
    missing: list[str] = []
    demand = next((d for d in data["demand"] if d["site"] == site["id"] and d["definition"] == old), None)
    if demand is None:
        missing.append("demand: no gross requirements")
    old_rec, new_rec = _supply(data, site["id"], old), _supply(data, site["id"], new)
    notes = []
    old_balance = (old_rec["on_hand"] - old_rec.get("quality_hold", 0)) if old_rec else 0
    new_balance = (new_rec["on_hand"] - new_rec.get("quality_hold", 0)) if new_rec else 0
    for label, rec in (("old revision", old_rec), ("new revision", new_rec)):
        if rec is not None and rec.get("wip") is None:
            missing.append(f"{label}: no work-in-progress data from MES")
        for wo in (rec or {}).get("wip") or []:
            if wo.get("consumes_component"):
                notes.append(f"{wo['work_order']} has already issued this part; its completion is not counted again as supply.")
    cut = date.fromisoformat(cutover_day)
    rows = []
    for index, (start, end) in enumerate(_buckets(data)):
        weekly = demand["weekly"][index] if demand and index < len(demand["weekly"]) else None
        days = (end - start).days
        old_days = max(0, min(days, (cut - start).days))
        old_demand = None if weekly is None else (weekly * old_days) // days
        new_demand = None if weekly is None else weekly - old_demand
        old_in, old_unconf = _receipts(old_rec, start, end, missing if index == 0 else [], "old revision")
        new_in, new_unconf = _receipts(new_rec, start, end, missing if index == 0 else [], "new revision")
        old_balance += old_in - (old_demand or 0)
        new_balance += new_in - (new_demand or 0)
        rows.append({"bucket_start": start.isoformat(), "old_demand": old_demand, "old_receipts": old_in, "old_balance": old_balance,
                     "new_demand": new_demand, "new_receipts": new_in, "new_balance": new_balance,
                     "unconfirmed_receipts": old_unconf + new_unconf, "cutover_in_bucket": start <= cut < end})
    first_short = next((r["bucket_start"] for r in rows if r["new_balance"] < 0), None)
    old_after = [po for po in (old_rec or {}).get("purchase_orders") or [] if po["due"] >= cutover_day]
    result = {
        "site": site["id"], "site_name": site["name"], "time_zone": site["time_zone"], "uom": (old_rec or new_rec or {}).get("uom"),
        "cutover_at": _cutover(site, cutover_day),
        "old_revision_excess_at_cutover": max(0, ([r["old_balance"] for r in rows if r["bucket_start"] < cutover_day] or [old_balance])[-1]) if not missing else None,
        "old_revision_receipts_after_cutover": sum(po["quantity"] for po in old_after if po["status"] == "confirmed"),
        "old_revision_shortage_before_cutover": min([0] + [r["old_balance"] for r in rows if r["bucket_start"] < cutover_day]) if not missing else None,
        "new_revision_first_shortage_week": first_short if not missing else None,
        "old_revision_orders_due_after_cutover": [{"id": po["id"], "line": po["line"], "quantity": po["quantity"], "due": po["due"],
                                                    "cancellable_until": po.get("cancellable_until")} for po in old_after],
        "buckets": rows, "notes": notes, "missing": missing, "complete": not missing,
    }
    return result


# ---------------------------------------------------------------- resolution

def _version(ds: Dataset, ref: dict[str, str]) -> dict[str, Any]:
    definition = ds.definitions.get(ref["definition"], {})
    return {"definition": ref["definition"], "revision": ref["revision"], "name": definition.get("name"), "class": definition.get("class"),
            "revision_matches_product_data": definition.get("revision") == ref["revision"],
            "sources": [{"supplier": s["supplier"], "status": s["status"], "effective_from": s.get("effective_from")}
                        for s in ds.raw.get("source_approvals", []) if s["definition"] == ref["definition"]]}


def _baselines(ds: Dataset, options: set[str]) -> list[dict[str, Any]]:
    return [{"baseline": b["id"], "revision": b["revision"], "platform": b["platform"], "market": b["market"],
             "uses": sorted(set(b["selection"]) & options)} for b in ds.raw.get("golden_baselines", []) if set(b["selection"]) & options]


def resolve_eco(ds: Dataset, eco_id: str, sites: list[str] | None = None) -> dict[str, Any]:
    data = load_data()
    eco = next((c for c in data["change_orders"] if c["id"] == eco_id), None)
    if eco is None:
        raise LookupError(f"Unknown NPI change order: {eco_id}")
    site_map = {s["id"]: s for s in data["sites"]}
    not_stocked = set(data.get("not_stocked_classes", []))
    items = []
    for item in eco["affected_items"]:
        old, new = _version(ds, item["old"]), _version(ds, item["new"])
        used = impact.where_used(ds, item["old"]["definition"], item["old"]["revision"])
        stocked = old["class"] not in not_stocked
        effectivity = []
        for eff in item["effectivity"]:
            if sites and eff["site"] not in sites:
                continue
            site = site_map.get(eff["site"])
            entry = {"site": eff["site"], "from": eff["from"], "cutover_at": _cutover(site, eff["from"]) if site else None}
            if not site:
                entry["missing"] = ["site is not in the site master"]
            elif stocked:
                entry["balance"] = site_balance(data, site, item["old"]["definition"], item["new"]["definition"], eff["from"])
            else:
                entry["balance"] = None
                entry["note"] = "Not a stocked part; no material balance applies."
            effectivity.append(entry)
        warnings = []
        if not old["revision_matches_product_data"] or not new["revision_matches_product_data"]:
            warnings.append("A revision on this change does not match the released product data.")
        if new["sources"] and not any(s["status"] == "approved" for s in new["sources"]):
            warnings.append("The new revision has no approved source yet.")
        if not new["sources"] and stocked:
            warnings.append("The new revision has no source record.")
        graph = analysis.where_used(ds, data, item["old"]["definition"], item["old"]["revision"], data["dataset"]["as_of"])
        risk = analysis.assess_risk(ds, data, list_events(ds), item["new"]["definition"], item["new"]["revision"], data["dataset"]["as_of"],
                                    [e["site"] for e in effectivity], exposed=(item["old"]["definition"], item["old"]["revision"])) if stocked else None
        items.append({"id": item["id"], "change_type": item["change_type"], "old": old, "new": new, "stocked": stocked,
                      "graph_impact": graph, "risk": risk,
                      "disposition_hint": item.get("disposition_hint"), "where_used": used,
                      "affected_baselines": _baselines(ds, {u["option"] for u in used}), "effectivity": effectivity, "warnings": warnings})
    missing = [f"{i['id']} {e['site']}: {m}" for i in items for e in i["effectivity"] for m in (e.get("missing") or (e.get("balance") or {}).get("missing") or [])]
    triggers = [e for e in list_events(ds) if e.get("id") in set(eco.get("triggered_by", []))]
    result = {"kind": "change_order", "change_order": {k: eco[k] for k in ("id", "uri", "title", "state", "reason", "organization", "created", "triggered_by")},
              "triggered_by": triggers, "affected_items": items, "as_of": data["dataset"]["as_of"], "sources": data["dataset"]["sources"],
              "evidence_mode": data["dataset"]["evidence_mode"], "complete": not missing, "missing": missing}
    result["rules"] = analysis.evaluate_rules(ds, data, result, data["dataset"]["as_of"])
    return result


def resolve_event(ds: Dataset, event_id: str, sites: list[str] | None = None, evaluation_date: str | None = None) -> dict[str, Any]:
    event = next((e for e in list_events(ds) if e.get("id") == event_id), None)
    if event is None:
        raise LookupError(f"Unknown supplier event: {event_id}")
    if event.get("status") == "unresolved":
        return {"kind": "supplier_event", "event": event, "complete": False, "missing": [event["resolution"]], "affected_baselines": [], "where_used": [], "site_exposure": [], "change_orders": []}
    data = load_data()
    graph = analysis.where_used(ds, data, event["definition"], event["revision"], data["dataset"]["as_of"])
    if event.get("source") == "portfolio":
        assessed = impact.assess_notice(ds, event_id, evaluation_date or data["dataset"]["as_of"])
        used, baselines = assessed["where_used"], assessed["affected_baselines"]
    else:
        options = {step["id"] for path in graph["paths"] for step in path if step["kind"] == "platform_option"}
        used = [{"platform": step["platform"], "domain": step["domain"], "option": step["id"], "quantity": step["quantity"]}
                for step in {s["id"]: s for path in graph["paths"] for s in path if s["kind"] == "platform_option"}.values()]
        baselines = _baselines(ds, options)
    risk = analysis.assess_risk(ds, data, list_events(ds), event["definition"], event["revision"], data["dataset"]["as_of"], sites)
    affected_parts = sorted({(s["id"], s["revision"]) for path in graph["paths"] for s in path if s["kind"] == "part"} - {(event["definition"], event["revision"])})
    changes = [c for c in data["change_orders"] if event_id in c.get("triggered_by", [])]
    site_map = {s["id"]: s for s in data["sites"]}
    exposure, missing = [], []
    for change in changes:
        for item in change["affected_items"]:
            if item["old"]["definition"] != event["definition"]:
                continue
            for eff in item["effectivity"]:
                if sites and eff["site"] not in sites:
                    continue
                balance = site_balance(data, site_map[eff["site"]], item["old"]["definition"], item["new"]["definition"], eff["from"])
                missing += [f"{eff['site']}: {m}" for m in balance["missing"]]
                ltb = event.get("last_time_buy")
                exposure.append({"site": eff["site"], "change_order": change["id"], "planned_cutover": eff["from"], "last_time_buy": ltb,
                                 "cutover_after_last_time_buy": bool(ltb) and eff["from"] > ltb,
                                 "old_revision_shortage_before_cutover": balance["old_revision_shortage_before_cutover"],
                                 "old_revision_excess_at_cutover": balance["old_revision_excess_at_cutover"],
                                 "complete": balance["complete"], "missing": balance["missing"]})
    if not changes:
        missing.append("No NPI change order references this event yet; site exposure is not assessed.")
    return {"kind": "supplier_event", "event": event, "where_used": used, "affected_baselines": baselines, "graph_impact": graph, "risk": risk,
            "affected_parts": [{"definition": d, "revision": r} for d, r in affected_parts],
            "change_orders": [{"id": c["id"], "title": c["title"], "state": c["state"]} for c in changes],
            "site_exposure": exposure, "complete": not missing, "missing": missing}


# ---------------------------------------------------------------- analysis runs

def create_run(ds: Dataset, *, eco_id: str | None, event_id: str | None, sites: list[str] | None, requested_by: str) -> dict[str, Any]:
    if bool(eco_id) == bool(event_id):
        raise ValueError("Give exactly one of an NPI change order or a supplier event.")
    result = resolve_eco(ds, eco_id, sites) if eco_id else resolve_event(ds, event_id, sites)
    run = {"id": "AR-" + uuid.uuid4().hex[:10], "created_at": _now(), "requested_by": requested_by, "mode": "analysis-only",
           "subject": {"change_order": eco_id} if eco_id else {"supplier_event": event_id}, "sites": sites or [],
           "state": "completed", "complete": result["complete"], "missing_count": len(result["missing"]),
           "result_hash": _hash(result), "result": result}
    state = _state()
    state["runs"].append(run)
    state["runs"] = state["runs"][-200:]
    _save(state)
    return run


def get_run(run_id: str) -> dict[str, Any]:
    run = next((r for r in _state()["runs"] if r["id"] == run_id), None)
    if run is None:
        raise LookupError(f"Unknown analysis run: {run_id}")
    return run


def list_runs(limit: int = 20) -> list[dict[str, Any]]:
    return [{k: r[k] for k in r if k != "result"} for r in reversed(_state()["runs"][-limit:])]


def catalog() -> dict[str, Any]:
    data = load_data()
    return {"change_orders": [{k: c[k] for k in ("id", "title", "state", "created")} | {"affected_items": len(c["affected_items"])} for c in data["change_orders"]],
            "sites": data["sites"], "as_of": data["dataset"]["as_of"], "evidence_mode": data["dataset"]["evidence_mode"]}
