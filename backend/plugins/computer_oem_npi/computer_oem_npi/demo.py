"""Run the phase 1 demonstration thread and write artifacts to the module's generated/ folder.

  python -m computer_oem_npi.demo [--date YYYY-MM-DD] [--out DIR]

Scenario: Golden baselines are assessed, a supplier discontinuation arrives, impact is traced,
alternatives are compared, a new candidate revision is created and the historical baseline is kept.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from . import export, golden, impact, rules, solver
from .model import MODULE_ROOT, Dataset


def run(evaluation_date: str = "2026-11-30", out: Path | None = None) -> dict:
    ds = Dataset.load()
    out = out or Path(os.environ.get("COEM_OUT", MODULE_ROOT.parents[2] / "deliverables" / "computer-oem-npi"))
    out.mkdir(parents=True, exist_ok=True)
    report: dict = {"dataset": ds.raw["dataset"], "evaluation_date": evaluation_date, "steps": []}

    # 0. Supplier notices from a JEP30 PartModel when the licensee's schema folder is configured.
    #    Otherwise the synthetic notice in the portfolio is used, and the report says so.
    from . import jep30
    instance = MODULE_ROOT / "synthetic" / "jep30" / "supplier-beta-ssd-1t-partmodel.xml"
    if os.environ.get("COEM_JEP30_SCHEMA_DIR"):
        ingested = jep30.ingest(instance, ds)
        if ingested["module_records"]["notices"]:
            ds.raw["notices"] = ingested["module_records"]["notices"]
        report["steps"].append({"step": "jep30_ingestion", "notice_source": "JEP30 PartModel",
                                **{k: ingested[k] for k in ("adapter", "instance", "structural_check", "loss_report", "module_records")},
                                "schema": {k: ingested["schema"][k] for k in ("edition", "profiled_paths", "unresolved_imports", "counts")}})
    else:
        report["steps"].append({"step": "jep30_ingestion", "notice_source": "portfolio (COEM_JEP30_SCHEMA_DIR not set)"})

    # 1. Variability: feasible space and an explained infeasible request, per platform.
    for platform_id in ds.platforms:
        markets = [m["id"] for m in ds.raw["markets"]]
        space = {m: solver.search(ds, platform_id, m, limit=500)["count"] for m in markets}
        report["steps"].append({"step": "feasible_space", "platform": platform_id, "feasible_by_market": space})
    nb_bad = ["nb-board", "nb-soc-a1", "nb-mem-so16", "nb-dsp-oled", "nb-bat-72", "nb-chg-65", "nb-ssd-1t", "nb-bios", "nb-ec", "nb-os-jp"]
    report["steps"].append({"step": "infeasible_explained", "platform": "plt-nb14", "market": "mkt-jp", "selection": nb_bad,
                            **solver.explain(ds, "plt-nb14", nb_bad, "mkt-jp")})
    r2_bad = ["r2-board", "r2-cpu-s2x2", "r2-mem-32x64", "r2-gpu-x4", "r2-nic-25", "r2-boot-1t", "r2-nvme-x8", "r2-psu-1100", "r2-bios", "r2-bmc", "r2-os"]
    report["steps"].append({"step": "infeasible_explained", "platform": "plt-r2", "market": "mkt-us", "selection": r2_bad,
                            **solver.explain(ds, "plt-r2", r2_bad, "mkt-us")})

    # 2. Golden baselines assessed against the rule registry and the release gate.
    snaps = [golden.snapshot(ds, b) for b in ds.raw["golden_baselines"]]
    findings, recommendations = {}, {}
    for snap in snaps:
        result = rules.assess(ds, platform_id=snap["resolved"]["platform"], selection=[], market=snap["resolved"]["market"],
                              evaluation_date=evaluation_date, snapshot=snap)
        findings[snap["content_hash"]] = result["findings"]
        recommendations[snap["content_hash"]] = result["recommendation"]
        report["steps"].append({"step": "golden_assessment", "baseline": snap["id"], "revision": snap["revision"],
                                "content_hash": snap["content_hash"], "recommendation": result["recommendation"],
                                "findings": [{k: f[k] for k in ("rule", "outcome", "explanation")} for f in result["findings"]]})

    # 3. Drift: observed (simulated) inventory against the approved server baseline.
    for obs in ds.raw.get("observed", []):
        base = next(s for s in snaps if s["id"] == obs["baseline"])
        report["steps"].append({"step": "observed_drift", "observed": obs["id"], "baseline": base["id"], "comparison": golden.compare(base, obs)})

    # 4. Supplier discontinuation: impact, reassessment and alternatives.
    notice_id = ds.raw["notices"][0]["id"]
    notice_impact = impact.assess_notice(ds, notice_id, evaluation_date)
    report["steps"].append({"step": "notice_impact", **notice_impact})

    # OWL RL role-chain inference must agree with the graph traversal.
    graph = export.to_graph(ds, snaps, findings=findings, recommendations=recommendations)
    inferred = export.infer_change_propagation(graph)
    report["steps"].append({"step": "owl_change_propagation", "inferred_impacts": inferred})

    # 5. New candidate revision for the first affected baseline, using the best feasible alternative.
    candidates = []
    for affected in notice_impact["affected_baselines"]:
        best = next((a for a in affected["alternatives"] if a["feasible"] and a["same_definition_class"]), None)
        if not best:
            continue
        base = next(s for s in snaps if s["id"] == affected["baseline"])
        cand = golden.derive_candidate(ds, base, {best["replace"]: best["with"]})
        result = rules.assess(ds, platform_id=cand["resolved"]["platform"], selection=[], market=cand["resolved"]["market"],
                              evaluation_date=evaluation_date, snapshot=cand)
        findings[cand["content_hash"]] = result["findings"]
        recommendations[cand["content_hash"]] = result["recommendation"]
        candidates.append(cand)
        report["steps"].append({"step": "candidate_revision", "baseline": base["id"], "from_revision": base["revision"],
                                "candidate_revision": cand["revision"], "replace": best["replace"], "with": best["with"],
                                "baseline_hash_unchanged": golden.verify(ds, base)["intact"],
                                "recommendation": result["recommendation"],
                                "open_items": {f["rule"]: f["explanation"] for f in result["findings"] if f["outcome"] in ("FAIL", "UNKNOWN")}})

    # 6. Evidence arrives (source approval, declaration, requalification); re-assess the candidate.
    updated = ds.with_updates(MODULE_ROOT / "synthetic" / "evidence-updates.json")
    for cand in candidates:
        result = rules.assess(updated, platform_id=cand["resolved"]["platform"], selection=[], market=cand["resolved"]["market"],
                              evaluation_date=evaluation_date, snapshot=golden.snapshot(updated, {
                                  "id": cand["id"], "revision": cand["revision"], "platform": cand["resolved"]["platform"],
                                  "market": cand["resolved"]["market"], "selection": [c["option"] for c in cand["resolved"]["components"]],
                                  "revision_of": cand["revision_of"]}))
        report["steps"].append({"step": "candidate_after_evidence", "baseline": cand["id"], "candidate_revision": cand["revision"],
                                "content_hash": result["content_hash"], "recommendation": result["recommendation"],
                                "findings": [{k: f[k] for k in ("rule", "outcome", "explanation")} for f in result["findings"]]})

    # Artifacts.
    full = export.to_graph(ds, snaps + candidates, findings=findings, recommendations=recommendations)
    full.serialize(out / "coem-demo-abox.ttl", format="turtle")
    export.add_variability(full, ds)
    export.importable_ontology(full).serialize(out / "coem-demo-ontology.ttl", format="turtle")
    conforms, text = export.shacl_report(ds, snaps + candidates)
    report["shacl"] = {"conforms": conforms, "report": text}
    first_affected = notice_impact["affected_baselines"][0]["baseline"] if notice_impact["affected_baselines"] else snaps[0]["id"]
    ceim = export.ceim_records(ds, next(s for s in snaps if s["id"] == first_affected), notice_id)
    (out / "coem-demo-source-records.json").write_text(json.dumps(
        export.source_records(ds, next(s for s in snaps if s["id"] == first_affected), notice_id), indent=1), encoding="utf-8")
    (out / "coem-demo-ceim-records.json").write_text(json.dumps(ceim, indent=2), encoding="utf-8")
    (out / "coem-demo-report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", default="2026-11-30")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    report = run(args.date, args.out)
    for step in report["steps"]:
        name = step["step"]
        if name in ("golden_assessment", "candidate_revision", "candidate_after_evidence"):
            print(f"{name}: {step.get('baseline')} -> {step['recommendation']['recommendation']}")
        elif name == "jep30_ingestion":
            print(f"{name}: {step['notice_source']}", step.get("structural_check", {}).get("conforms_to_profile", ""), len(step.get("loss_report", {}).get("unmapped_values", [])), "unmapped")
        elif name == "feasible_space":
            print(f"{name}: {step['platform']} {step['feasible_by_market']}")
        elif name == "infeasible_explained":
            print(f"{name}: {step['platform']} rules {[v.get('rule') for v in step['violations']]}")
        elif name == "notice_impact":
            print(f"{name}: {step['notice']['id']} affects {[a['baseline'] for a in step['affected_baselines']]}")
        elif name == "owl_change_propagation":
            print(f"{name}: {len(step['inferred_impacts'])} inferred impact(s)")
        elif name == "observed_drift":
            print(f"{name}: {[r['definition'] for r in step['comparison'] if r['status'] == 'nonconformant']} nonconformant")
    print("shacl conforms:", report["shacl"]["conforms"])


if __name__ == "__main__":
    main()
