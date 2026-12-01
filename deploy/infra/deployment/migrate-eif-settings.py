"""Rename former DEPO_* setting names to EIF_* in configuration files. Values are never changed or printed.

  python deploy/infra/deployment/migrate-eif-settings.py [--env-file .env.local] [--check-only]

Covers the root environment file plus frontend/.env.local and backend/.env when present. A one-time
backup (<file>.pre-eif-settings) is kept. When a file already defines EIF_X, the old DEPO_X line is
commented out instead of renamed. Running it again changes nothing.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
KEY = re.compile(r"^(\s*)DEPO_([A-Za-z0-9_]+)(\s*=)")
ANY_KEY = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=")


def migrate_file(path: Path, *, check_only: bool) -> dict:
    lines = path.read_text(encoding="utf-8-sig").splitlines(keepends=True)
    defined = {m.group(1) for line in lines if (m := ANY_KEY.match(line))}
    renamed, superseded, output = [], [], []
    for line in lines:
        match = KEY.match(line)
        if not match:
            output.append(line)
            continue
        new_key = "EIF_" + match.group(2)
        if new_key in defined:
            superseded.append(new_key)
            output.append("# former name superseded by " + new_key + ": " + line.lstrip())
        else:
            renamed.append(new_key)
            output.append(match.group(1) + new_key + line[match.end(2):])
    report = {"file": str(path), "renamed": renamed, "superseded_old_lines": superseded}
    if (renamed or superseded) and not check_only:
        backup = path.with_name(path.name + ".pre-eif-settings")
        if not backup.exists():
            shutil.copy2(path, backup)
        temporary = path.with_name(path.name + ".migrating")
        temporary.write_text("".join(output), encoding="utf-8", newline="")
        temporary.replace(path)
        report["backup"] = str(backup)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--env-file", default=".env.local")
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    env = Path(args.env_file)
    env = env if env.is_absolute() else ROOT / env
    candidates = [env, ROOT / "frontend" / ".env.local", ROOT / "backend" / ".env"]
    files = []
    for candidate in dict.fromkeys(candidates):
        if candidate.is_file() and not candidate.is_symlink():
            files.append(migrate_file(candidate, check_only=args.check_only))
    changed = sum(len(item["renamed"]) + len(item["superseded_old_lines"]) for item in files)
    print(json.dumps({"status": "ok", "check_only": args.check_only, "changed_settings": changed, "files": files}, indent=1))


if __name__ == "__main__":
    main()
