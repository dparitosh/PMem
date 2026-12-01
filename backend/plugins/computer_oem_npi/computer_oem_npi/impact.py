"""Supplier notice impact: where-used, affected baselines, reassessment and qualified alternatives.

Impact identifies candidates for assessment. It never changes or revokes a Golden baseline.
"""
from __future__ import annotations

from typing import Any

from . import golden as golden_mod
from . import rules, solver
from .model import Dataset


def where_used(ds: Dataset, definition_id: str, revision: str) -> list[dict[str, Any]]:
    if ds.definitions.get(definition_id, {}).get("revision") != revision:
        return []
    hits = []
    for platform in ds.raw["platforms"]:
        for domain in platform["domains"]:
            for option in domain["options"]:
                if option["definition"] == definition_id:
                    hits.append({"platform": platform["id"], "domain": domain["id"], "option": option["id"], "quantity": option["quantity"]})
    return hits


def assess_notice(ds: Dataset, notice_id: str, evaluation_date: str) -> dict[str, Any]:
    notice = next((n for n in ds.raw.get("notices", []) if n["id"] == notice_id), None)
    if notice is None:
        raise ValueError(f"Unknown notice: {notice_id}")
    used = where_used(ds, notice["definition"], notice["revision"])
    used_options = {u["option"] for u in used}
    affected = []
    for baseline in ds.raw.get("golden_baselines", []):
        hit = [o for o in baseline["selection"] if o in used_options]
        if not hit:
            continue
        snap = golden_mod.snapshot(ds, baseline)
        qualifications = [q["id"] for q in ds.raw.get("qualifications", [])
                          if q["platform"] == baseline["platform"] and set(q["tested_selection"]) == set(baseline["selection"])]
        alternatives = []
        options = ds.options(baseline["platform"])
        for option_id in hit:
            domain = options[option_id]["domain"]
            for candidate_id, candidate in options.items():
                if candidate["domain"] != domain or candidate_id == option_id or candidate["definition"] == notice["definition"]:
                    continue
                cand = golden_mod.derive_candidate(ds, snap, {option_id: candidate_id})
                selection = [c["option"] for c in cand["resolved"]["components"]]
                feasible = solver.explain(ds, baseline["platform"], selection, baseline["market"])
                result = rules.assess(ds, platform_id=baseline["platform"], selection=selection, market=baseline["market"],
                                      evaluation_date=evaluation_date)
                alternatives.append({
                    "replace": option_id, "with": candidate_id, "definition": candidate["definition"],
                    "same_definition_class": ds.definitions[candidate["definition"]]["class"] == ds.definitions[options[option_id]["definition"]]["class"],
                    "feasible": feasible["feasible"], "violations": feasible["violations"],
                    "candidate_revision": cand["revision"], "candidate_hash": cand["content_hash"],
                    "recommendation": result["recommendation"]["recommendation"],
                    "open_items": {f["rule"]: f["outcome"] for f in result["findings"] if f["outcome"] in (rules.FAIL, rules.UNKNOWN)},
                })
        alternatives.sort(key=lambda a: (not a["feasible"], not a["same_definition_class"], a["with"]))
        affected.append({"baseline": baseline["id"], "revision": baseline["revision"], "content_hash": snap["content_hash"],
                         "baseline_status": "golden (unchanged; requires change assessment)",
                         "affected_options": hit, "qualifications_to_reassess": qualifications, "alternatives": alternatives})
    return {"notice": notice, "where_used": used, "affected_baselines": affected}
