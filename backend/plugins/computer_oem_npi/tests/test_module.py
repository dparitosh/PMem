import copy
import json
import os
import sys
from pathlib import Path

import pytest

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from computer_oem_npi import export, golden, impact, rules, solver  # noqa: E402
from computer_oem_npi.model import Dataset  # noqa: E402

DATE = "2026-11-30"
NB_GOLDEN = ["nb-board", "nb-soc-a1", "nb-mem-16", "nb-dsp-fhd", "nb-bat-56", "nb-chg-65", "nb-ssd-1t", "nb-bios", "nb-ec", "nb-os-en"]


@pytest.fixture(scope="module")
def ds():
    return Dataset.load()


def nb_with(**swap):
    return [swap.get(o, o) for o in NB_GOLDEN]


# ---------- configuration solver ----------
def test_golden_selection_is_feasible(ds):
    assert solver.explain(ds, "plt-nb14", NB_GOLDEN, "mkt-us")["feasible"]


def test_memory_technology_conflict_is_explained_with_rule(ds):
    result = solver.explain(ds, "plt-nb14", nb_with(**{"nb-mem-16": "nb-mem-so16"}), "mkt-us")
    assert not result["feasible"]
    assert {v["rule"] for v in result["violations"]} == {"HW02"}


def test_power_boundary_uses_quantities_and_redundancy(ds):
    base = ["r2-board", "r2-cpu-s2x2", "r2-mem-32x64", "r2-nic-25", "r2-boot-1t", "r2-bios-24", "r2-bmc", "r2-os"]
    # 60 + 540 + 256 + 15 + 12 = 883 W demand; N+1 leaves one 1100 W supply.
    assert solver.explain(ds, "plt-r2", base + ["r2-psu-1100"], "mkt-us")["feasible"]
    over = solver.explain(ds, "plt-r2", base + ["r2-gpu-x2", "r2-psu-1100"], "mkt-us")
    assert [v["rule"] for v in over["violations"]] == ["HW05"]
    assert over["violations"][0]["observed"] == {"demand": 1583, "supply": 1100}
    assert solver.explain(ds, "plt-r2", base + ["r2-gpu-x2", "r2-psu-1600"], "mkt-us")["feasible"]


def test_market_scope_and_cardinality(ds):
    jp = solver.explain(ds, "plt-nb14", nb_with(**{"nb-os-en": "nb-os-jp", "nb-bat-56": "nb-bat-72"}), "mkt-jp")
    assert {v["rule"] for v in jp["violations"]} == {"MKT01"}
    missing = solver.explain(ds, "plt-nb14", [o for o in NB_GOLDEN if o != "nb-ssd-1t"], "mkt-us")
    assert any(v["constraint"] == "cardinality:storage" for v in missing["violations"])


def test_search_is_reproducible_and_bounded(ds):
    first = solver.search(ds, "plt-nb14", "mkt-us", limit=500)
    second = solver.search(ds, "plt-nb14", "mkt-us", limit=500)
    assert first["feasible"] == second["feasible"] and first["count"] == 96 and not first["truncated"]
    assert all(not solver.check(ds, "plt-nb14", sel, "mkt-us") for sel in first["feasible"])
    assert solver.search(ds, "plt-nb14", "mkt-us", limit=5)["truncated"]


def test_unknown_constraint_type_fails_closed(ds):
    raw = copy.deepcopy(ds.raw)
    raw["platforms"][0]["constraints"].append({"id": "x", "rule": "HW99", "type": "not-a-type"})
    other = Dataset(raw, ds.rules, ds.class_closure)
    assert not solver.explain(other, "plt-nb14", NB_GOLDEN, "mkt-us")["feasible"]


# ---------- generalization: a new product line as data only ----------
def test_new_platform_added_as_data_only(ds):
    raw = copy.deepcopy(ds.raw)
    raw["definitions"] += [
        {"id": "brd-w7", "class": "SystemBoard", "name": "Workstation board W7", "revision": "A", "attributes": {"socket": "SKT-W", "consumes": {"power_w": 40}}},
        {"id": "cpu-w1", "class": "Processor", "name": "Workstation CPU W1", "revision": "A", "attributes": {"socket": "SKT-W", "memory_type": "DDR5", "consumes": {"power_w": 125}, "provides": {"pcie_lanes": 28}}},
        {"id": "cpu-w9", "class": "Processor", "name": "Workstation CPU W9", "revision": "A", "attributes": {"socket": "SKT-W", "memory_type": "DDR5", "consumes": {"power_w": 250}, "provides": {"pcie_lanes": 28}}},
        {"id": "psu-750", "class": "PowerSupply", "name": "750 W PSU", "revision": "A", "attributes": {"provides": {"power_w": 750}}},
    ]
    raw["platforms"].append({
        "id": "plt-w7", "class": "DesktopPlatform", "family": "test", "name": "Workstation W7", "revision": "A",
        "domains": [
            {"id": "board", "label": "Board", "min": 1, "max": 1, "options": [{"id": "w-board", "definition": "brd-w7", "quantity": 1}]},
            {"id": "cpu", "label": "CPU", "min": 1, "max": 1, "options": [{"id": "w-cpu1", "definition": "cpu-w1", "quantity": 1}, {"id": "w-cpu9", "definition": "cpu-w9", "quantity": 1}]},
            {"id": "memory", "label": "Memory", "min": 1, "max": 1, "options": [{"id": "w-mem", "definition": "rdimm-32", "quantity": 4}]},
            {"id": "gpu", "label": "GPU", "min": 0, "max": 1, "options": [{"id": "w-gpu", "definition": "gpu-g1", "quantity": 1}]},
            {"id": "psu", "label": "PSU", "min": 1, "max": 1, "options": [{"id": "w-psu", "definition": "psu-750", "quantity": 1}]},
        ],
        "constraints": [
            {"id": "w-socket", "rule": "HW01", "type": "attribute_equal", "domains": ["board", "cpu"], "attribute": "socket"},
            {"id": "w-power", "rule": "HW05", "type": "capacity", "resource": "power_w"},
            {"id": "w-lanes", "rule": "HW03", "type": "capacity", "resource": "pcie_lanes"},
        ]})
    other = Dataset(raw, ds.rules, ds.class_closure)
    found = solver.search(other, "plt-w7", "mkt-us")
    # 4 combinations; W9 + GPU exceeds 750 W (40+250+24+350 = 664 fits); all fit power, lanes 16 <= 28.
    assert found["count"] == 4
    assert solver.explain(other, "plt-w7", ["w-board", "w-cpu9", "w-mem", "w-gpu", "w-psu"], "mkt-us")["feasible"]
    result = rules.assess(other, platform_id="plt-w7", selection=["w-board", "w-cpu1", "w-mem", "w-psu"], market="mkt-us", evaluation_date=DATE)
    by_rule = {f["rule"]: f["outcome"] for f in result["findings"]}
    assert by_rule["HW07"] == "NOT_APPLICABLE"  # notebook-only rule, chosen by ontology class
    assert by_rule["SC01"] == "FAIL"  # no source approvals were supplied for the new parts
    assert result["recommendation"]["recommendation"] == "NO_GO"


# ---------- rules and gate ----------
def test_missing_declaration_is_unknown_not_compliant(ds):
    result = rules.assess(ds, platform_id="plt-r2", selection=["r2-board", "r2-cpu-s1x2", "r2-mem-16x32", "r2-nic-25", "r2-boot-1t-c", "r2-psu-1100", "r2-bios", "r2-bmc", "r2-os"],
                          market="mkt-us", evaluation_date=DATE)
    sc02 = next(f for f in result["findings"] if f["rule"] == "SC02")
    assert sc02["outcome"] == "UNKNOWN" and "brd-r2@B" in sc02["missing"]


def test_pending_source_is_unknown_and_qualification_scope_is_exact(ds):
    result = rules.assess(ds, platform_id="plt-nb14", selection=nb_with(**{"nb-ssd-1t": "nb-ssd-1t-c"}), market="mkt-us", evaluation_date=DATE)
    by_rule = {f["rule"]: f for f in result["findings"]}
    assert by_rule["SC01"]["outcome"] == "UNKNOWN"
    assert by_rule["QUAL01"]["outcome"] == "UNKNOWN"
    assert set(by_rule["QUAL01"]["coverage"].values()) == {"scope_mismatch"}
    assert result["recommendation"]["recommendation"] == "INSUFFICIENT_EVIDENCE"


def test_notice_blocks_golden_and_evidence_update_allows_go(ds):
    snap = golden.snapshot(ds, ds.raw["golden_baselines"][0])
    assessed = rules.assess(ds, platform_id="plt-nb14", selection=[], market="mkt-us", evaluation_date=DATE, snapshot=snap)
    assert assessed["recommendation"]["blockers"] == ["SC04"]
    updated = ds.with_updates(MODULE / "synthetic" / "evidence-updates.json")
    cand = golden.derive_candidate(updated, golden.snapshot(updated, updated.raw["golden_baselines"][0]), {"nb-ssd-1t": "nb-ssd-1t-c"})
    after = rules.assess(updated, platform_id="plt-nb14", selection=[], market="mkt-us", evaluation_date=DATE, snapshot=cand)
    assert after["recommendation"]["recommendation"] == "GO"
    assert "human approval" in after["recommendation"]["authorization"]


def test_evidence_update_appends_without_overwriting(ds):
    before = json.dumps(ds.raw, sort_keys=True)
    updated = ds.with_updates(MODULE / "synthetic" / "evidence-updates.json")
    assert json.dumps(ds.raw, sort_keys=True) == before
    assert len(updated.raw["source_approvals"]) == len(ds.raw["source_approvals"]) + 1


# ---------- golden baseline ----------
def test_golden_hash_is_stable_and_tamper_evident(ds):
    snap = golden.snapshot(ds, ds.raw["golden_baselines"][0])
    assert snap["content_hash"] == golden.snapshot(ds, ds.raw["golden_baselines"][0])["content_hash"]
    tampered = copy.deepcopy(snap)
    tampered["resolved"]["components"][0]["revision"] = "Z"
    assert golden.verify(ds, snap)["intact"] and not golden.verify(ds, tampered)["intact"]


def test_candidate_revision_never_modifies_baseline(ds):
    snap = golden.snapshot(ds, ds.raw["golden_baselines"][0])
    frozen = json.dumps(snap, sort_keys=True)
    cand = golden.derive_candidate(ds, snap, {"nb-ssd-1t": "nb-ssd-1t-c"})
    assert json.dumps(snap, sort_keys=True) == frozen
    assert cand["revision"] == 2 and cand["status"] == "candidate" and cand["revision_of"] == "GC-NB14-US r1"
    assert cand["content_hash"] != snap["content_hash"]


def test_observed_drift_statuses(ds):
    snap = golden.snapshot(ds, ds.raw["golden_baselines"][1])
    rows = {r["definition"]: r["status"] for r in golden.compare(snap, ds.raw["observed"][0])}
    assert rows["bios-r2"] == "nonconformant" and rows["bmc-r2"] == "conformant"
    partial = {"components": {"brd-r2": "B", "extra-card": "1"}}
    rows = {r["definition"]: r["status"] for r in golden.compare(snap, partial)}
    assert rows["cpu-s1"] == "unknown" and rows["extra-card"] == "not_applicable"
    excepted = {"components": {"bios-r2": "2.2.0"}, "exceptions": [{"definition": "bios-r2", "approved_revision": "2.2.0", "reason": "Field hold, expires 2027-01-31"}]}
    assert {r["definition"]: r["status"] for r in golden.compare(snap, excepted)}["bios-r2"] == "approved_exception"


# ---------- change impact, OWL and SHACL ----------
def test_notice_impact_traces_both_platforms_and_alternatives(ds):
    result = impact.assess_notice(ds, "SN-2026-0412", DATE)
    assert {u["platform"] for u in result["where_used"]} == {"plt-nb14", "plt-r2"}
    nb = next(a for a in result["affected_baselines"] if a["baseline"] == "GC-NB14-US")
    assert nb["qualifications_to_reassess"] == ["QR-NB14-DVT-01", "QR-NB14-DVT-02", "QR-NB14-DVT-03"]
    assert nb["alternatives"][0]["with"] == "nb-ssd-1t-c" and nb["alternatives"][0]["feasible"]
    r2 = next(a for a in result["affected_baselines"] if a["baseline"] == "GC-R2-US")
    infeasible = next(a for a in r2["alternatives"] if a["with"] == "r2-nvme-x8")
    assert not infeasible["feasible"]


def test_owl_role_chain_matches_graph_traversal(ds):
    snaps = [golden.snapshot(ds, b) for b in ds.raw["golden_baselines"]]
    inferred = export.infer_change_propagation(export.to_graph(ds, snaps))
    assert [o.rsplit("/", 1)[-1] for _, o in inferred] == ["GC-NB14-US-r1", "GC-R2-US-r1"]


def test_shacl_detects_missing_approval(ds):
    snap = golden.snapshot(ds, ds.raw["golden_baselines"][0])
    assert export.shacl_report(ds, [snap])[0]
    broken = copy.deepcopy(snap)
    broken["approval"] = None  # status stays "golden", so it is still typed GoldenConfiguration
    graph = export.to_graph(ds, [broken])
    from pyshacl import validate
    from rdflib import Graph
    conforms, _, text = validate(graph, shacl_graph=Graph().parse(export.SHAPES_FILE), ont_graph=Graph().parse(export.ONTOLOGY_FILE), inference="rdfs")
    assert not conforms and "hasApproval" in text


def test_module_ontology_is_isolated_and_parses():
    from rdflib import Graph
    g = Graph().parse(MODULE / "ontology" / "computer-oem-npi-v1.ttl")
    subjects = {str(s) for s in g.subjects() if not str(s).startswith("n")}
    assert all(s.startswith("https://depo.example.org/modules/computer-oem-npi/") for s in subjects if s.startswith("http"))


# ---------- shared CEIM mapping pack ----------
def test_ceim_mapping_pack_normalizes_module_records(ds):
    snap = golden.snapshot(ds, ds.raw["golden_baselines"][0])
    records = export.ceim_records(ds, snap, "SN-2026-0412")
    types = {e["ceim_type"] for e in records["entities"]}
    assert {"Product", "Configuration", "Part", "Assembly", "Change"} <= types
    assert {r["relationship"] for r in records["relationships"]} == {"HAS_PART", "IMPACTS"}
    assert all(e["provenance"]["mapping_pack"] == "computer-oem-npi" for e in records["entities"])


# ---------- JEP30 adapter (needs the licensee's local schemas) ----------
JEP30_DIR = os.environ.get("COEM_JEP30_SCHEMA_DIR")


@pytest.mark.skipif(not JEP30_DIR, reason="COEM_JEP30_SCHEMA_DIR not set; JEP30 schemas are not bundled")
def test_jep30_notice_resolves_through_explicit_crosswalk(ds):
    from computer_oem_npi import jep30
    result = jep30.ingest(MODULE / "synthetic" / "jep30" / "supplier-beta-ssd-1t-partmodel.xml", ds)
    assert result["structural_check"]["conforms_to_profile"]
    notice = result["module_records"]["notices"][0]
    assert (notice["definition"], notice["revision"], notice["supplier"]) == ("ssd-1t", "A", "sup-beta")
    alt = result["module_records"]["alternative_assertions"][0]
    assert alt["definition"] == "ssd-1t-c" and "not an OEM approval" in alt["status"]
    assert "/PartModel/PartDataChangedTimestamp" in result["loss_report"]["unmapped_values"]


@pytest.mark.skipif(not JEP30_DIR, reason="COEM_JEP30_SCHEMA_DIR not set")
def test_jep30_unknown_part_is_unresolved_not_guessed(ds, tmp_path):
    from computer_oem_npi import jep30
    text = (MODULE / "synthetic" / "jep30" / "supplier-beta-ssd-1t-partmodel.xml").read_text(encoding="utf-8")
    other = tmp_path / "unknown.xml"
    other.write_text(text.replace("SYN-BETA-NV1T-A<", "SYN-BETA-UNKNOWN<"), encoding="utf-8")
    result = jep30.ingest(other, ds)
    assert not result["module_records"]["notices"] and result["module_records"]["unresolved"]


@pytest.mark.skipif(not JEP30_DIR, reason="COEM_JEP30_SCHEMA_DIR not set")
def test_jep30_structural_check_flags_unknown_element(ds, tmp_path):
    from computer_oem_npi import jep30
    text = (MODULE / "synthetic" / "jep30" / "supplier-beta-ssd-1t-partmodel.xml").read_text(encoding="utf-8")
    bad = tmp_path / "bad.xml"
    bad.write_text(text.replace("<PartDetails-Array/>", "<PartDetails-Array/><NotAJep30Element>x</NotAJep30Element>"), encoding="utf-8")
    assert jep30.ingest(bad, ds)["structural_check"]["unknown_paths"] == ["/PartModel/NotAJep30Element"]


# ---------- parametric HW/FW/SW compatibility, staging and hierarchy ----------
def test_firmware_minimum_from_processor_revision(ds):
    bad = solver.explain(ds, "plt-nb14", nb_with(**{"nb-soc-a1": "nb-soc-a2", "nb-chg-65": "nb-chg-100"}), "mkt-us")
    fw = [v for v in bad["violations"] if v["rule"] == "FW02"]
    assert fw and fw[0]["parameter"] == {"class": "BIOS", "min": "1.5.0", "max": None, "observed": "1.4.0"}
    assert solver.explain(ds, "plt-nb14", nb_with(**{"nb-soc-a1": "nb-soc-a2", "nb-chg-65": "nb-chg-100", "nb-bios": "nb-bios-15"}), "mkt-us")["feasible"]


def test_software_requires_firmware_version(ds):
    bad = solver.explain(ds, "plt-r2", ["r2-board", "r2-cpu-s1x2", "r2-mem-16x32", "r2-nic-25", "r2-boot-1t", "r2-psu-1100", "r2-bios", "r2-bmc", "r2-os"], "mkt-us")
    assert bad["feasible"]  # BMC 7.2.0 satisfies the OS minimum 7.1.0
    raw = copy.deepcopy(ds.raw)
    next(d for d in raw["definitions"] if d["id"] == "bmc-r2")["revision"] = "7.0.5"
    other = Dataset(raw, ds.rules, ds.class_closure)
    v = solver.explain(other, "plt-r2", ["r2-board", "r2-cpu-s1x2", "r2-mem-16x32", "r2-nic-25", "r2-boot-1t", "r2-psu-1100", "r2-bios", "r2-bmc", "r2-os"], "mkt-us")["violations"]
    assert {x["rule"] for x in v} == {"SW01"} and v[0]["parameter"]["observed"] == "7.0.5"


def test_numeric_headroom_boundary(ds):
    v = solver.explain(ds, "plt-nb14", nb_with(**{"nb-soc-a1": "nb-soc-a2", "nb-bios": "nb-bios-15"}), "mkt-us")["violations"]
    hw8 = next(x for x in v if x["rule"] == "HW08")
    assert hw8["parameter"] == {"left": 65.0, "op": ">=", "factor": 1.6, "right": 45.0, "required": 72.0, "unit": "W"}


def test_version_ordering():
    assert solver.version_key("1.10.0") > solver.version_key("1.9.9") and solver.version_key("B") > solver.version_key("A")


def test_stages_run_in_order_and_block_dependents(ds):
    result = rules.assess(ds, platform_id="plt-nb14", selection=nb_with(**{"nb-soc-a1": "nb-soc-a2"}), market="mkt-us", evaluation_date=DATE)
    assert result["stages"]["S1"] == "failed"
    assert {k for k, v in result["stages"].items() if v == "blocked"} == {"S2", "S3", "S4", "S5"}  # S6 SWRL has no dependency
    orders = [f["order"] for f in result["findings"]]
    assert orders == sorted(orders)
    skipped = [f for f in result["findings"] if f.get("skipped")]
    assert skipped and all(f["outcome"] == "UNKNOWN" for f in skipped)


def test_rule_applicability_follows_class_hierarchy(ds):
    golden_r2 = golden.snapshot(ds, ds.raw["golden_baselines"][1])
    found = {f["rule"]: f for f in rules.assess(ds, platform_id="plt-r2", selection=[], market="mkt-us", evaluation_date=DATE, snapshot=golden_r2)["findings"]}
    assert found["HW01"]["applies_via"] == ["EnterpriseServer", "ServerPlatform"]
    assert found["HW07"]["outcome"] == "NOT_APPLICABLE" and found["HW07"]["applies_via"] is None


def test_viewer_api_explains_and_recommends_fix():
    from fastapi.testclient import TestClient
    from computer_oem_npi.viewer import app
    client = TestClient(app)
    assert client.get("/api/model").json()["stages"][0]["id"] == "S1"
    body = {"platform": "plt-nb14", "market": "mkt-us", "selection": nb_with(**{"nb-soc-a1": "nb-soc-a2"})}
    data = client.post("/api/assess", json=body).json()
    assert not data["explanation"]["feasible"] and data["assessment"]["recommendation"]["recommendation"] == "NO_GO"
    fixes = {f["domain"]: f["feasible_choices"] for f in data["repairs"]}
    assert ["nb-soc-a1"] in fixes["soc"]
    options = [{c["domain"] for c in r["changes"]} for r in data["combined_repairs"]]
    assert options == [{"soc"}, {"bios", "charger"}]  # minimal fixes only: swap SoC, or keep A2 and upgrade both
    assert client.post("/api/assess", json={**body, "selection": ["unknown"]}).status_code == 422


# ---------- SWRL engine and natural-language rule governance ----------
def test_swrl_validation_rejects_unsafe_and_unknown_terms():
    from rdflib import Graph
    from computer_oem_npi import swrl
    vocab = swrl.vocabulary(Graph().parse(export.ONTOLOGY_FILE))
    ok = swrl.parse("SupplierNotice(?n) ^ affectsDefinition(?n, ?d) ^ ResolvedConfiguration(?c) ^ hasComponent(?c, ?d) -> impactsConfiguration(?n, ?c)")
    assert swrl.validate(ok, vocab) == []
    assert any("not DL-safe" in p for p in swrl.validate(swrl.parse("SupplierNotice(?n) -> impactsConfiguration(?n, ?c)"), vocab))
    assert any("Unknown class" in p for p in swrl.validate(swrl.parse("LaunchParty(?x) -> BlockedConfiguration(?x)"), vocab))
    with pytest.raises(ValueError):
        swrl.parse("SupplierNotice(?n)")


def test_swrl_chain_and_builtin(ds):
    from rdflib import Graph
    from computer_oem_npi import swrl
    snaps = [golden.snapshot(ds, b) for b in ds.raw["golden_baselines"]]
    graph = export.to_graph(ds, snaps)
    rules_ = [swrl.parse(r["swrl"]) for r in ds.rules["rules"] if r.get("engine") == "swrl"][:2]
    out = swrl.run(rules_, graph, Graph().parse(export.ONTOLOGY_FILE))
    reassess = [i for i in out["inferred"] if i["rule"] == 1]
    assert len(reassess) == 5  # 3 notebook + 2 server qualification records, via the CHG01 conclusion
    q = swrl.parse('Option(?o) ^ quantity(?o, ?n) ^ swrlb:greaterThanOrEqual(?n, 16) -> Option(?o)')
    assert swrl.validate(q, swrl.vocabulary(Graph().parse(export.ONTOLOGY_FILE))) == []


def test_swrl_literal_is_not_a_variable(ds):
    from rdflib import Graph
    from computer_oem_npi import swrl
    onto = Graph().parse(export.ONTOLOGY_FILE)
    snap = golden.snapshot(ds, ds.raw["golden_baselines"][0])
    passing = [{"rule": "HW02", "rule_version": "1.0", "outcome": "PASS", "explanation": "ok"}]
    graph = export.to_graph(ds, [snap], findings={snap["content_hash"]: passing})
    gate = swrl.parse('Finding(?f) ^ outcome(?f, "FAIL") ^ assessesConfiguration(?f, ?c) -> BlockedConfiguration(?c)')
    assert swrl.run([gate], graph, onto)["inferred"] == []  # a PASS finding must not block


def test_swrl_stage_runs_only_approved_rules(ds):
    snap = golden.snapshot(ds, ds.raw["golden_baselines"][0])
    found = {f["rule"]: f for f in rules.assess(ds, platform_id="plt-nb14", selection=[], market="mkt-us", evaluation_date=DATE, snapshot=snap)["findings"]}
    assert "BlockedConfiguration" in found["GATE01"]["explanation"] and found["CHG02"]["stage"] == "S6"


def test_nl_rule_governance_requires_validation_and_human_approval(ds, tmp_path, monkeypatch):
    from computer_oem_npi import governance
    monkeypatch.setattr(governance, "STORE", tmp_path / "gov.json")
    drafts = iter([
        {"category": "change", "swrl": "SupplierNotice(?n) ^ requiresReassessment(?n, ?q) ^ qualifies(?q, ?c) -> BlockedConfiguration(?c)"},
        {"category": "change", "swrl": "SupplierNotice(?n) -> BlockedConfiguration(?c)"},
        {"error": "not expressible"}])
    monkeypatch.setattr(governance, "draft", lambda text: {"provider": "test", "model": "stub", "prompt_sha256": "0" * 64, "raw_output": "", "parsed": next(drafts)})
    good = governance.propose("Reassessed qualification blocks the configuration.", "Paritosh")
    assert good["status"] == "awaiting_approval" and good["dry_run"]["inferred_count"] == 2
    bad = governance.propose("Unsafe rule.", "Paritosh")
    assert bad["status"] == "failed_validation"
    off = governance.propose("Plan a launch party.", "Paritosh")
    assert off["status"] == "not_expressible"
    with pytest.raises(ValueError):
        governance.decide(bad["id"], "Paritosh", "approve", "trying")
    assert all(r["id"] != "NL01" for r in governance.effective_rules(ds)["rules"])  # not executable before approval
    approved = governance.decide(good["id"], "Paritosh", "approve", "Matches change policy")
    assert approved["rule_id"] == "NL01"
    eff = governance.effective_rules(ds)
    assert any(r["id"] == "NL01" and "approved by Paritosh" in r["provenance"] for r in eff["rules"])
    assert "NL01" in next(s for s in eff["stages"] if s["id"] == "S6")["rules"]
    assert [a["action"] for a in governance.load()["audit"]] == ["proposed", "proposed", "proposed", "approve"]


def test_viewer_governance_requires_verified_personal_key(monkeypatch):
    from fastapi.testclient import TestClient
    from computer_oem_npi import governance, viewer
    monkeypatch.setattr(governance, "_llm_environment", lambda: "test")
    client = TestClient(viewer.app)
    assert client.post("/api/rules/propose", json={"text": "A rule sentence"}).status_code == 401
    assert client.post("/api/rules/propose", json={"text": "A rule sentence"}, headers={"X-Approval-Key": "not-a-key"}).status_code == 403
    assert client.post("/api/rules/P-x/decision", json={"decision": "approve", "reason": "ok ok"}).status_code == 401
    assert client.post("/api/identity").status_code == 401
    assert client.get("/health").json()["status"] == "ok"


def test_rule_drafting_uses_ollama_through_platform_runtime(monkeypatch):
    """Customer environments run Ollama; drafting must not require a cloud provider."""
    import asyncio
    import types
    from computer_oem_npi import governance
    sent = {}

    class Runnable:
        def __init__(self, **kwargs): sent['endpoint'] = kwargs['endpoint']
        async def ainvoke(self, body):
            sent['body'] = body
            return {'message': {'content': '{"swrl": "x"}'}}

    runtime = types.SimpleNamespace(OllamaRestRunnable=Runnable,
                                    prompt_messages=lambda system, user: [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}],
                                    native_content=lambda result, op: result['message']['content'])

    async def load():
        return runtime

    monkeypatch.setattr('backend.core.llm_runtime.load_ollama_interface', load)
    monkeypatch.setattr('backend.core.ollama_auth.ollama_generation_route', lambda: ('http://ollama.local/api/chat', 'chat'))
    monkeypatch.setattr('backend.agentic_service.local_llm.settings', lambda: ('ollama', 'llama3:latest', 'http://ollama.local', 30, {}))
    monkeypatch.delenv('COEM_LLM_PROVIDER', raising=False)
    monkeypatch.setenv('USE_LLM', 'ollama')
    assert governance._llm_environment() == 'ollama'
    assert asyncio.run(governance._ask('ollama', 'sys', 'rule')) == '{"swrl": "x"}'
    assert sent['body']['model'] == 'llama3:latest' and sent['body']['messages'][1]['content'] == 'rule'
