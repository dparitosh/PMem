"""Load the industry-standard schema files the application needs (AP242, AP239, QIF).

Only the files listed in config/standards/industry-standard-schemas.json are copied. ISO SMRL files are
licensed to the customer and are copied from SMRL_SOURCE_DIR (the SMRL root that contains data/);
QIF 3.0 is bundled and can be replaced from QIF_SOURCE_DIR. The result is recorded with SHA-256
digests in data/standard-schemas.lock.json.

  python deploy/infra/deployment/load-standard-schemas.py --list
  python deploy/infra/deployment/load-standard-schemas.py --env-file .env.local [--check-only] [--strict]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MANIFEST = ROOT / "config" / "standards" / "industry-standard-schemas.json"
LOCK = ROOT / "data" / "standard-schemas.lock.json"


def read_env(env_file: Path | None) -> dict[str, str]:
    values: dict[str, str] = {}
    if env_file and env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip('"').strip("'")
    for key in ("SMRL_SOURCE_DIR", "QIF_SOURCE_DIR"):
        if os.environ.get(key):
            values[key] = os.environ[key]
    return values


def digest(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            sha.update(block)
    return sha.hexdigest()


def safe_join(base: Path, relative: str) -> Path:
    if Path(relative).is_absolute() or ".." in Path(relative).parts or ":" in relative:
        raise ValueError(f"Unsafe path in standard-schema manifest: {relative}")
    target = (base / relative).resolve()
    if base.resolve() not in target.parents:
        raise ValueError(f"Manifest path escapes its root: {relative}")
    return target


def regular_file(path: Path) -> bool:
    return path.is_file() and not path.is_symlink()


def load(values: dict[str, str], *, check_only: bool, strict: bool) -> dict:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != 1:
        raise ValueError("Unsupported standard-schema manifest")
    lock_name = str(LOCK.relative_to(ROOT)) if ROOT in LOCK.parents else str(LOCK)
    report: dict = {"status": "ok", "standards": [], "lock_file": lock_name.replace("\\", "/")}
    locked: list[dict] = []
    problems: list[str] = []
    for standard in manifest["standards"]:
        setting = standard.get("source_setting", "")
        source_dir = values.get(setting, "").strip()
        source = Path(source_dir) if source_dir else None
        if source is not None and not source.is_dir():
            raise ValueError(f"{setting} is not a folder: {source_dir}")
        target_root = ROOT / standard.get("target_root", "")
        entry = {"id": standard["id"], "title": standard["title"], "source": str(source) if source else standard["source"],
                 "loaded": [], "already_present": [], "missing": []}
        for item in standard["files"]:
            target = safe_join(target_root, item["path"])
            origin = safe_join(source, item["path"]) if source else None
            if origin is not None and regular_file(origin):
                if regular_file(target) and digest(target) == digest(origin):
                    entry["already_present"].append(item["path"])
                elif check_only:
                    entry["loaded"].append(item["path"] + " (would copy)")
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    temporary = target.with_name(target.name + ".loading")
                    shutil.copyfile(origin, temporary)
                    temporary.replace(target)
                    entry["loaded"].append(item["path"])
            elif regular_file(target):
                entry["already_present"].append(item["path"])
            elif item.get("required"):
                entry["missing"].append(item["path"])
            if regular_file(target):
                locked.append({"standard": standard["id"], "path": str(target.relative_to(ROOT)).replace("\\", "/"),
                               "sha256": digest(target), "bytes": target.stat().st_size})
        entry["complete"] = not entry["missing"]
        if entry["missing"]:
            hint = f"set {setting} to the folder that contains them" if setting else "restore the release"
            message = (f"{standard['title']}: missing {len(entry['missing'])} required file(s); {hint}: "
                       + ", ".join(entry["missing"]))
            if standard.get("required"):
                problems.append(message)
            entry["message"] = message
        report["standards"].append(entry)
    if problems:
        report["status"] = "incomplete"
        report["problems"] = problems
    if not check_only:
        LOCK.parent.mkdir(parents=True, exist_ok=True)
        LOCK.write_text(json.dumps({"schema_version": 1, "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                    "files": locked}, indent=1) + "\n", encoding="utf-8")
    if problems and strict:
        raise SystemExit(json.dumps(report, indent=1))
    return report


def list_files() -> str:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    lines = []
    for standard in manifest["standards"]:
        need = "required" if standard.get("required") else "optional"
        lines.append(f"{standard['title']} [{need}; source: {standard['source']}, setting {standard.get('source_setting')}]")
        for item in standard["files"]:
            lines.append(f"  {'*' if item.get('required') else ' '} {item['path']}  - {item['role']}")
    lines.append("(* = required within that standard)")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--env-file", default=".env.local")
    parser.add_argument("--check-only", action="store_true", help="report what would be copied; write nothing")
    parser.add_argument("--strict", action="store_true", help="fail when a required standard is incomplete")
    parser.add_argument("--list", action="store_true", help="print the exact files each standard needs")
    args = parser.parse_args()
    if args.list:
        print(list_files())
        return
    env_path = Path(args.env_file)
    if not env_path.is_absolute():
        env_path = ROOT / env_path
    print(json.dumps(load(read_env(env_path), check_only=args.check_only, strict=args.strict), indent=1))


if __name__ == "__main__":
    try:
        main()
    except ValueError as exc:
        print(json.dumps({"status": "error", "error": str(exc)}), file=sys.stderr)
        raise SystemExit(2)
