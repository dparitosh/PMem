"""Change intelligence Phase 5: controlled write-back to a sandbox PLM.

The sandbox stands in for an OSLC change management provider that supports ETags. It holds one resource per
change order and one per affected item, each with an ETag. Write-back follows spec section 4.6 and section 13:

- Only an Approved workflow whose baseline is still fresh and whose plan hash recomputes identically is transferred.
- Each action has a precondition, an idempotency key and a receipt. Before writing, the action fetches a fresh copy,
  checks it against the snapshot (semantic drift) and writes with If-Match. Afterwards it rereads to verify.
- HTTP 412 or drift stops the transfer, invalidates the approval and returns the run to Snapshot.
- A transient failure stops dependent actions and blocks the run. A retry with the same idempotency key rereads
  every unfinished action first and never repeats one that already took effect.
- A duplicate request with the same idempotency key returns the recorded transfer.
Nothing here touches a real PLM, ERP or MES system.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Callable

from . import change, change_solver, change_workflow as wf

SANDBOX = Path(os.environ.get("COEM_PLM_SANDBOX", change.REPO / "data" / "computer-oem-npi" / "plm-sandbox.json"))
FAULTS: dict[str, Callable[[dict], None]] = {}  # drills and tests: action id -> raises or mutates before the write


class PreconditionFailed(RuntimeError):
    """HTTP 412: the resource changed since it was read."""


class Drift(RuntimeError):
    """The fresh copy no longer matches what the plan was analyzed against."""


# ---------------------------------------------------------------- sandbox provider

def _etag(document) -> str:
    return '"' + hashlib.sha256(json.dumps(document, sort_keys=True).encode("utf-8")).hexdigest()[:20] + '"'


def _seed() -> dict[str, Any]:
    data = change.load_data()
    resources = {}
    for eco in data["change_orders"]:
        resources[eco["uri"]] = {"type": "ChangeRequest", "id": eco["id"], "state": eco["state"], "released_plan": None}
        for item in eco["affected_items"]:
            resources[f"{eco['uri']}/affected-items/{item['id']}"] = {
                "type": "AffectedItem", "id": item["id"], "change_order": eco["id"], "old": item["old"], "new": item["new"],
                "effectivity": {e["site"]: e["from"] for e in item["effectivity"]}, "disposition": {}}
    return {"provider": "sandbox-plm", "etag_support": True, "resources": resources}


def _load() -> dict[str, Any]:
    if SANDBOX.is_file():
        return json.loads(SANDBOX.read_text(encoding="utf-8"))
    return _seed()


def _write(store) -> None:
    SANDBOX.parent.mkdir(parents=True, exist_ok=True)
    tmp = SANDBOX.with_suffix(".tmp")
    tmp.write_text(json.dumps(store, indent=1), encoding="utf-8")
    tmp.replace(SANDBOX)


def plm_get(uri: str) -> tuple[dict[str, Any], str]:
    resource = _load()["resources"].get(uri)
    if resource is None:
        raise LookupError(f"Sandbox PLM has no resource {uri}")
    return copy.deepcopy(resource), _etag(resource)


def plm_put(uri: str, document: dict[str, Any], if_match: str) -> str:
    store = _load()
    current = store["resources"].get(uri)
    if current is None:
        raise LookupError(f"Sandbox PLM has no resource {uri}")
    if _etag(current) != if_match:
        raise PreconditionFailed(f"412 Precondition Failed for {uri}")
    store["resources"][uri] = document
    _write(store)
    return _etag(document)


def reset_sandbox() -> None:
    _write(_seed())


# ---------------------------------------------------------------- plan to actions

def _actions(workflow, scenario, submission, data, key) -> list[dict[str, Any]]:
    eco = change_solver._eco(data, scenario["change_order"])
    out = []
    for entry in scenario["entries"]:
        plan = entry["plan"]
        if not plan:
            continue
        original = next(e["from"] for i in eco["affected_items"] if i["id"] == entry["item"] for e in i["effectivity"] if e["site"] == entry["site"])
        disposition = sorted(({"bucket": a["bucket"], "action": a["action"], "quantity": a["quantity"]} for a in plan["allocations"]),
                             key=lambda a: (a["bucket"], a["action"]))
        action_id = f"A{len(out) + 1}"
        out.append({"id": action_id, "kind": "set_effectivity_and_disposition", "uri": f"{eco['uri']}/affected-items/{entry['item']}",
                    "site": entry["site"], "precondition": {"effectivity": original},
                    "target": {"effectivity": plan["cutover"], "disposition": {"plan_hash": submission["plan_hash"], "lines": disposition}},
                    "idempotency_key": f"{key}:{action_id}", "status": "pending", "receipt": None})
    out.append({"id": f"A{len(out) + 1}", "kind": "release_change", "uri": eco["uri"], "site": None, "depends_on": [a["id"] for a in out],
                "precondition": {"state": eco["state"]}, "target": {"state": "Released", "released_plan": submission["plan_hash"]},
                "idempotency_key": f"{key}:A{len(out) + 1}", "status": "pending", "receipt": None})
    return out


def _applied(action, resource) -> bool:
    target = action["target"]
    if action["kind"] == "release_change":
        return resource["state"] == target["state"] and resource.get("released_plan") == target["released_plan"]
    return resource["effectivity"].get(action["site"]) == target["effectivity"] and resource["disposition"].get(action["site"]) == target["disposition"]


def _drifted(action, resource) -> str | None:
    if action["kind"] == "release_change":
        return None if resource["state"] == action["precondition"]["state"] else f"NPI change order state is {resource['state']}, analyzed as {action['precondition']['state']}"
    now = resource["effectivity"].get(action["site"])
    if now != action["precondition"]["effectivity"]:
        return f"{action['site']} effectivity is {now}, analyzed as {action['precondition']['effectivity']}"
    if resource["disposition"].get(action["site"]):
        return f"{action['site']} already has a disposition from another plan"
    return None


def _apply(action, resource):
    document = copy.deepcopy(resource)
    if action["kind"] == "release_change":
        document.update(state="Released", released_plan=action["target"]["released_plan"])
    else:
        document["effectivity"][action["site"]] = action["target"]["effectivity"]
        document["disposition"][action["site"]] = action["target"]["disposition"]
    return document


# ---------------------------------------------------------------- transfer

def _invalidate(ds, workflow, scenario, reason):
    for s in scenario.get("submissions", []):
        if s["status"] == "approved":
            s["status"] = "invalidated"
            s["invalidated"] = {"at": change._now(), "reason": reason}
    change_solver._store(scenario)
    wf.resnapshot(ds, workflow, reason)


def transfer(ds, workflow_id: str, actor: str, idempotency_key: str, initiator: str | None = None) -> dict[str, Any]:
    if initiator == "agent":
        raise PermissionError("Agents cannot write back; an authorized person transfers the approved plan.")
    workflow = wf.get_workflow(workflow_id)
    record = workflow.get("transfer")
    if record and record["idempotency_key"] == idempotency_key and record["status"] == "completed":
        return {**record, "duplicate": True}
    if record and record["idempotency_key"] != idempotency_key and record["status"] in ("completed", "blocked"):
        raise ValueError(f"A transfer for this plan already exists under another idempotency key ({record['status']}); "
                         "retry with the original key.")
    # A run that stopped mid-transfer (state WriteBack, record running) is resumed with its own key; the baseline checks below still apply.
    resuming = bool(record and record["idempotency_key"] == idempotency_key and record["status"] in ("running", "blocked"))
    if not resuming and (workflow["state"] not in ("Approved", "Blocked") or (workflow["state"] == "Blocked" and (workflow["blocked"] or {}).get("step") != "WriteBack")):
        wf.sync(workflow_id)
        workflow = wf.get_workflow(workflow_id)
        if workflow["state"] != "Approved":
            raise ValueError(f"The workflow is in {workflow['state']}; only an approved plan can be written back.")
    scenario = change_solver.get_scenario(workflow["scenario"])
    approved = [s for s in scenario.get("submissions", []) if s["status"] == "approved"]
    if not approved:
        raise ValueError("No approved plan; the approval was invalidated.")
    submission = approved[-1]
    data = change.load_data()
    recomputed = change_solver.plan_hash(change_solver.canonical_plan(change_solver._eco(data, scenario["change_order"]), scenario, data))
    if recomputed != submission["plan_hash"] or workflow["steps"]["Snapshot"]["output"]["fingerprint"] != wf.fingerprint():
        _invalidate(ds, workflow, scenario, "Plan hash or baseline changed before write-back.")
        raise wf.StaleBaseline("The plan recomputed from current data differs from the approved plan; the run returns to Snapshot.")
    if not record or record["idempotency_key"] != idempotency_key:
        record = {"idempotency_key": idempotency_key, "plan_hash": submission["plan_hash"], "requested_by": actor, "started_at": change._now(),
                  "provider": "sandbox-plm", "status": "running", "attempts": 0, "actions": _actions(workflow, scenario, submission, data, idempotency_key)}
    elif record["plan_hash"] != submission["plan_hash"]:
        raise ValueError("This idempotency key was used for a different plan.")
    record["attempts"] += 1
    record["status"] = "running"
    workflow["transfer"] = record
    if workflow["state"] != "WriteBack":
        if workflow["state"] == "Blocked":
            workflow["blocked"] = None
        wf._transition(workflow, "WriteBack", attempt=record["attempts"], actor=actor)
    wf._put(workflow)

    for action in record["actions"]:
        if action["status"] == "verified":
            continue
        if any(a["status"] != "verified" for a in record["actions"] if a["id"] in action.get("depends_on", [])):
            action["status"] = "not_started"
            continue
        try:
            resource, etag = plm_get(action["uri"])  # fresh copy
            if action["status"] in ("failed", "unknown", "written") and _applied(action, resource):
                action.update(status="verified", receipt={**(action["receipt"] or {}), "verified_at": change._now(), "etag": etag,
                                                          "note": "Already applied; confirmed by reread, not repeated."})
                continue
            problem = _drifted(action, resource)
            if problem:
                raise Drift(problem)
            if action["id"] in FAULTS:
                FAULTS[action["id"]](action)
            new_etag = plm_put(action["uri"], _apply(action, resource), etag)
            action.update(status="written", receipt={"at": change._now(), "if_match": etag, "etag": new_etag, "idempotency_key": action["idempotency_key"]})
            reread, reread_etag = plm_get(action["uri"])
            if not _applied(action, reread):
                raise Drift("reread does not show the written values")
            action["status"] = "verified"
            action["receipt"].update(verified_at=change._now(), reread_etag=reread_etag)
        except (PreconditionFailed, Drift) as exc:
            action.update(status="failed", error=str(exc))
            for later in record["actions"]:
                if later["status"] == "pending":
                    later["status"] = "not_started"
            record.update(status="invalidated", finished_at=change._now(), error=str(exc))
            workflow["transfer"] = record
            wf._put(workflow)
            _invalidate(ds, workflow, scenario, f"Write-back stopped: {exc}. The approval is invalidated; re-analyze.")
            raise wf.StaleBaseline(f"Write-back stopped: {exc}. The approval is invalidated and the run returns to Snapshot.") from exc
        except Exception as exc:  # transient, or any unexpected failure: the outcome of this write is unknown, so the run blocks and a retry rereads it
            action.update(status="unknown", error=f"{type(exc).__name__}: {exc}")
            for later in record["actions"]:
                if later["status"] == "pending":
                    later["status"] = "not_started"
            reason = f"Write-back partially failed at {action['id']} ({action['error']}). Dependent actions stopped; retry with the same idempotency key."
            record.update(status="blocked", error=reason)
            workflow["transfer"] = record
            workflow["blocked"] = {"step": "WriteBack", "reason": reason, "at": change._now()}
            wf._transition(workflow, "Blocked", reason=reason)
            wf._put(workflow)
            return {**record, "duplicate": False}
    record.update(status="completed", finished_at=change._now(), error=None)
    workflow["transfer"] = record
    wf._transition(workflow, "Released", plan_hash=record["plan_hash"])
    wf._put(workflow)
    return {**record, "duplicate": False}


def executions(workflow_id: str) -> dict[str, Any]:
    """Action receipts and a fresh reconciliation against the sandbox PLM."""
    workflow = wf.get_workflow(workflow_id)
    record = workflow.get("transfer")
    if not record:
        return {"workflow": workflow_id, "state": workflow["state"], "transfer": None, "reconciliation": [], "r09": r09(workflow)}
    rows = []
    for action in record["actions"]:
        resource, etag = plm_get(action["uri"])
        rows.append({"action": action["id"], "kind": action["kind"], "site": action["site"], "status": action["status"],
                     "in_plm": _applied(action, resource), "etag": etag,
                     "reconciled": _applied(action, resource) == (action["status"] == "verified")})
    return {"workflow": workflow_id, "state": workflow["state"], "transfer": record, "reconciliation": rows, "r09": r09(workflow, rows)}


def r09(workflow, rows=None) -> dict[str, Any]:
    from .change_analysis import RULES
    rule = {"rule": "R09", "statement": RULES["R09"]}
    record = workflow.get("transfer")
    if not record:
        return {**rule, "outcome": "NOT_YET_APPLICABLE", "explanation": "Nothing has been written back.", "evidence": []}
    rows = rows or []
    unreconciled = [r["action"] for r in rows if not r["reconciled"]]
    if record["status"] == "completed" and workflow["state"] == "Released" and not unreconciled:
        return {**rule, "outcome": "PASS", "explanation": "The change is released in PLM and every action is confirmed by reread.", "evidence": [record["plan_hash"]]}
    return {**rule, "outcome": "FAIL", "explanation": f"Transfer {record['status']}; actions not reconciled or release not confirmed.",
            "evidence": unreconciled or [record.get("error") or record["status"]]}
