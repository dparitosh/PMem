#!/usr/bin/env python
"""Attach one engineering source file to a draft CR and submit it for review."""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sys
from pathlib import Path

import requests


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Submit an engineering file to governed ingestion.")
    parser.add_argument("file_path", help="Source STEP, ReqIF, QIF, PLMXML, XML, JSON, or schema file.")
    parser.add_argument(
        "--base-url", default=os.getenv("IMPORT_SERVICE_URL", "http://127.0.0.1:8014"),
        help="Ingestion service root; defaults to IMPORT_SERVICE_URL or local port 8014.",
    )
    parser.add_argument("--change-id", help="Reuse an existing draft Change Request UUID.")
    parser.add_argument("--configuration-id", default="", help="Optional retained configuration digest.")
    parser.add_argument("--profile", default="auto", help="Configured source profile, or auto.")
    parser.add_argument("--job-id", default="semantic-source-validation", help="Approved data-job identifier.")
    parser.add_argument("--job-version", default="1.0.0", help="Approved data-job semantic version.")
    parser.add_argument("--source-system", default="", help="Optional source-system provenance value.")
    parser.add_argument("--request-timeout", type=int, default=300, help="Request timeout in seconds (must be positive).")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.request_timeout <= 0:
        print(json.dumps({"status": "error", "message": "--request-timeout must be positive"}, indent=2))
        return 2
    source = Path(args.file_path).expanduser().resolve()
    if not source.is_file():
        print(json.dumps({"status": "error", "message": f"File not found: {source}"}, indent=2))
        return 2
    token = os.getenv("INGESTION_WRITE_TOKEN", "").strip()
    if not token:
        print(json.dumps({"status": "error", "message": "Configure INGESTION_WRITE_TOKEN for this session."}, indent=2))
        return 2
    mime_type = mimetypes.guess_type(source.name)[0] or "application/octet-stream"
    base = args.base_url.rstrip("/") + "/api/v1/import"
    options = {"headers": {"Authorization": f"Bearer {token}"}, "timeout": args.request_timeout}
    change_id = args.change_id
    try:
        if not change_id:
            draft = requests.post(base + "/changes", data={"filename": source.name}, **options)
            draft.raise_for_status()
            change_id = draft.json()["task_id"]
        from uuid import UUID
        change_id = str(UUID(change_id))
        with source.open("rb") as handle:
            staged = requests.post(
                f"{base}/changes/{change_id}/governed-source",
                files={"file": (source.name, handle, mime_type)},
                data={
                    "profile": args.profile, "job_id": args.job_id, "job_version": args.job_version,
                    "source_system": args.source_system, "configuration_id": args.configuration_id,
                },
                **options,
            )
        staged.raise_for_status()
        submitted = requests.post(f"{base}/{change_id}/change/submit", json={}, **options)
        submitted.raise_for_status()
        print(json.dumps(submitted.json(), indent=2, default=str))
        return 0
    except (ValueError, KeyError):
        print(json.dumps({"status": "error", "message": "Invalid or unconfirmed Change Request identity."}, indent=2))
        return 1
    except requests.RequestException as exc:
        status = getattr(exc.response, "status_code", None)
        # Avoid echoing backend response bodies, which can contain source data
        # or internal diagnostics. The HTTP status remains actionable.
        detail = f"HTTP {status}" if status else "connection or timeout failure"
        print(json.dumps({"status": "error", "message": "Governed import failed", "detail": detail, "change_id": change_id}, indent=2))
        return 1


if __name__ == "__main__":
    sys.exit(main())
