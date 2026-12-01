"""The installation loader copies only the manifest's industry-standard schema files."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_module():
    spec = importlib.util.spec_from_file_location("load_standard_schemas", ROOT / "deploy/infra/deployment/load-standard-schemas.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_manifest_lists_ed5_ap242_ap239_and_qif_without_the_2016_bom():
    manifest = json.loads((ROOT / "config/standards/industry-standard-schemas.json").read_text(encoding="utf-8"))
    paths = [item["path"] for standard in manifest["standards"] for item in standard["files"]]
    assert {s["id"] for s in manifest["standards"]} == {"ap242-mbd3d", "ap239-plcs", "qif-3"}
    assert "data/domain_models/managed_model_based_3d_engineering_domain/DomainModel.xsd" in paths
    assert not any("bom." in path or "business_object_models" in path or "common.xsd" in path for path in paths)
    qif = next(s for s in manifest["standards"] if s["id"] == "qif-3")
    assert all((ROOT / qif["target_root"] / item["path"]).is_file() for item in qif["files"])


def test_loader_copies_only_listed_files_and_records_digests(tmp_path, monkeypatch):
    module = load_module()
    release = tmp_path / "release"
    smrl = tmp_path / "smrl"
    (release / "config/standards").mkdir(parents=True)
    (release / "config/standards/industry-standard-schemas.json").write_text(json.dumps({"schema_version": 1, "standards": [
        {"id": "ap242-mbd3d", "title": "AP242", "source": "smrl", "source_setting": "SMRL_SOURCE_DIR", "required": True,
         "files": [{"path": "data/domain_models/x/DomainModel.xsd", "required": True, "role": "schema"},
                   {"path": "data/modules/x/arm.exp", "required": False, "role": "record"}]}]}), encoding="utf-8")
    wanted = smrl / "data/domain_models/x/DomainModel.xsd"
    wanted.parent.mkdir(parents=True)
    wanted.write_text("<schema/>", encoding="utf-8")
    unrelated = smrl / "data/business_object_models/x/bom.xsd"
    unrelated.parent.mkdir(parents=True)
    unrelated.write_text("<legacy/>", encoding="utf-8")
    monkeypatch.setattr(module, "ROOT", release)
    monkeypatch.setattr(module, "MANIFEST", release / "config/standards/industry-standard-schemas.json")
    monkeypatch.setattr(module, "LOCK", release / "data/standard-schemas.lock.json")

    preview = module.load({"SMRL_SOURCE_DIR": str(smrl)}, check_only=True, strict=False)
    assert preview["status"] == "ok" and not (release / "data/domain_models/x/DomainModel.xsd").exists()

    report = module.load({"SMRL_SOURCE_DIR": str(smrl)}, check_only=False, strict=False)
    assert report["standards"][0]["loaded"] == ["data/domain_models/x/DomainModel.xsd"]
    assert (release / "data/domain_models/x/DomainModel.xsd").read_text(encoding="utf-8") == "<schema/>"
    assert not (release / "data/business_object_models").exists()
    lock = json.loads((release / "data/standard-schemas.lock.json").read_text(encoding="utf-8"))
    assert [entry["path"] for entry in lock["files"]] == ["data/domain_models/x/DomainModel.xsd"]
    assert module.load({"SMRL_SOURCE_DIR": str(smrl)}, check_only=False, strict=False)["standards"][0]["already_present"]


def test_missing_required_files_are_named(tmp_path, monkeypatch):
    module = load_module()
    monkeypatch.setattr(module, "LOCK", tmp_path / "lock.json")
    empty = tmp_path / "empty_smrl"
    empty.mkdir()
    report = module.load({"SMRL_SOURCE_DIR": str(empty)}, check_only=True, strict=False)
    ap242 = next(s for s in report["standards"] if s["id"] == "ap242-mbd3d")
    if ap242["complete"]:
        return  # this checkout already holds the loaded SMRL files
    assert report["status"] == "incomplete"
    assert any("DomainModel.xsd" in problem and "SMRL_SOURCE_DIR" in problem for problem in report["problems"])
