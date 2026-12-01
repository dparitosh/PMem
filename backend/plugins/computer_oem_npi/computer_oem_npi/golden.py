"""Golden configuration snapshots: canonical form, content hash, revisions and drift comparison."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from .model import Dataset


def resolve(ds: Dataset, platform_id: str, selection: list[str], market: str) -> dict[str, Any]:
    """Canonical resolved configuration: exact options, definitions, revisions, quantities, sources."""
    options = ds.options(platform_id)
    definitions = ds.definitions
    approvals = ds.raw.get("source_approvals", [])
    components = []
    for option_id in sorted(selection):
        option = options[option_id]
        definition = definitions[option["definition"]]
        sources = sorted(a["supplier"] for a in approvals
                         if a["definition"] == definition["id"] and a["revision"] == definition["revision"] and a["status"] == "approved")
        components.append({"option": option_id, "domain": option["domain"], "definition": definition["id"],
                           "class": definition["class"], "revision": definition["revision"],
                           "quantity": option["quantity"], "approved_sources": sources})
    platform = ds.platform(platform_id)
    return {"platform": platform_id, "platform_revision": platform["revision"], "market": market, "components": components}


def content_hash(resolved: dict[str, Any]) -> str:
    canonical = json.dumps(resolved, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return "sha256:" + hashlib.sha256(canonical.encode("ascii")).hexdigest()


def snapshot(ds: Dataset, baseline: dict[str, Any]) -> dict[str, Any]:
    resolved = resolve(ds, baseline["platform"], baseline["selection"], baseline["market"])
    return {"id": baseline["id"], "revision": baseline["revision"], "status": "golden" if baseline.get("approval") else "candidate",
            "approval": baseline.get("approval"), "revision_of": baseline.get("revision_of"),
            "resolved": resolved, "content_hash": content_hash(resolved)}


def verify(ds: Dataset, snap: dict[str, Any]) -> dict[str, Any]:
    """Immutability check: recompute the hash from the recorded resolution."""
    recomputed = content_hash(snap["resolved"])
    return {"intact": recomputed == snap["content_hash"], "recorded": snap["content_hash"], "recomputed": recomputed}


def derive_candidate(ds: Dataset, golden: dict[str, Any], replace: dict[str, str]) -> dict[str, Any]:
    """New candidate revision with options replaced (old -> new). The Golden baseline is not modified."""
    selection = [replace.get(c["option"], c["option"]) for c in golden["resolved"]["components"]]
    baseline = {"id": golden["id"], "revision": golden["revision"] + 1, "platform": golden["resolved"]["platform"],
                "market": golden["resolved"]["market"], "selection": selection,
                "revision_of": f"{golden['id']} r{golden['revision']}"}
    return snapshot(ds, baseline)


def compare(golden: dict[str, Any], observed: dict[str, Any]) -> list[dict[str, Any]]:
    """Per-component status: conformant, nonconformant, unknown, not_applicable or approved_exception."""
    seen = dict(observed.get("components") or {})
    exceptions = {(e["definition"], e.get("approved_revision")) for e in observed.get("exceptions", []) if e.get("reason") not in (None, "", "n/a")}
    rows = []
    for component in golden["resolved"]["components"]:
        definition, expected = component["definition"], component["revision"]
        if definition not in seen:
            status, actual = "unknown", None
        else:
            actual = seen.pop(definition)
            if actual == expected:
                status = "conformant"
            elif (definition, actual) in exceptions:
                status = "approved_exception"
            else:
                status = "nonconformant"
        rows.append({"definition": definition, "expected": expected, "observed": actual, "status": status})
    for definition, actual in sorted(seen.items()):
        rows.append({"definition": definition, "expected": None, "observed": actual, "status": "not_applicable"})
    return rows
