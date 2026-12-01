"""Settings are named EIF_*; former DEPO_* names keep working and are migrated without touching values."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def migration():
    spec = importlib.util.spec_from_file_location("migrate_eif_settings", ROOT / "deploy/infra/deployment/migrate-eif-settings.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_renames_keys_keeps_values_and_is_idempotent(tmp_path):
    env = tmp_path / ".env.local"
    env.write_text("# comment\nDEPO_ROUTING_MODE=local\nNEO4J_URI=bolt://h:7687\nDEPO_FRONTEND_PORT = 3100 # inline\n"
                   "DEPO_SERVICE_HOST=127.0.0.1\nEIF_SERVICE_HOST=10.0.0.5\n", encoding="utf-8")
    report = migration().migrate_file(env, check_only=False)
    text = env.read_text(encoding="utf-8")
    assert report["renamed"] == ["EIF_ROUTING_MODE", "EIF_FRONTEND_PORT"]
    assert report["superseded_old_lines"] == ["EIF_SERVICE_HOST"]
    assert "EIF_ROUTING_MODE=local\n" in text and "EIF_FRONTEND_PORT = 3100 # inline\n" in text
    assert "NEO4J_URI=bolt://h:7687" in text and "EIF_SERVICE_HOST=10.0.0.5" in text
    assert "\n# former name superseded by EIF_SERVICE_HOST: DEPO_SERVICE_HOST=127.0.0.1" in text
    assert (tmp_path / ".env.local.pre-eif-settings").read_text(encoding="utf-8").startswith("# comment\nDEPO_ROUTING_MODE")
    again = migration().migrate_file(env, check_only=False)
    assert again["renamed"] == [] and again["superseded_old_lines"] == []
    assert env.read_text(encoding="utf-8") == text
    assert "value" not in json.dumps(report).lower()


def test_check_only_writes_nothing(tmp_path):
    env = tmp_path / ".env.local"
    env.write_text("DEPO_ROUTING_MODE=local\n", encoding="utf-8")
    assert migration().migrate_file(env, check_only=True)["renamed"] == ["EIF_ROUTING_MODE"]
    assert env.read_text(encoding="utf-8") == "DEPO_ROUTING_MODE=local\n"
    assert not (tmp_path / ".env.local.pre-eif-settings").exists()


def test_process_environment_accepts_former_names_and_eif_wins():
    from backend.eif_platform.settings_compat import apply_legacy_setting_names
    environ = {"DEPO_ROUTING_MODE": "local", "DEPO_SERVICE_HOST": "old", "EIF_SERVICE_HOST": "new"}
    assert sorted(apply_legacy_setting_names(environ)) == ["DEPO_ROUTING_MODE", "DEPO_SERVICE_HOST"]
    assert environ["EIF_ROUTING_MODE"] == "local" and environ["EIF_SERVICE_HOST"] == "new"


def test_templates_and_code_use_only_eif_setting_names():
    import re
    import subprocess
    tracked = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True).splitlines()
    allowed = {"deploy/infra/deployment/retired-files.json", "deploy/infra/deployment/migrate-eif-settings.py",
               "backend/eif_platform/settings_compat.py", "backend/tests/test_eif_setting_names.py",
               "deploy/infra/windows/runtime-config.ps1", "deploy/infra/linux/common.sh",
               # Historical inventories record former file contents verbatim.
               "docs/repository-cleanup-2026-10-10.json", "docs/customer-release-cleanup-2026-10-10.json"}
    offenders = []
    for name in tracked:
        path = ROOT / name
        if name in allowed or not path.is_file() or path.suffix in {".png", ".jpg", ".zip", ".pdf", ".jar", ".pptx", ".docx"}:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        # Also catch names right after an escaped newline/tab in string literals ("\nDEPO_X").
        if re.search(r"(?:(?<![A-Za-z0-9_])|(?<=\\[ntr]))DEPO_[A-Z0-9]", text):
            offenders.append(name)
    assert offenders == []
