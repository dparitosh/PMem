"""Change intelligence Phase 4: durable agent workflow, evidence-cited briefing and CCB approval.

The workflow follows the state machine of spec section 6:

    Intake -> Snapshot -> ImpactAnalysis -> RiskAssessment -> ScenarioSolve -> ConflictReview
      (bounded revision back to ScenarioSolve) -> Validation -> AnalystReview | Blocked
    AnalystReview -> CCBReview (submission) ; CCBReview -> AnalystReview (reject) | Approved (exact plan hash)
    Approved -> WriteBack when the baseline is fresh, else Snapshot

Every step result is checkpointed to the state file before the next step starts, so a crashed or interrupted
run resumes at the first step without a checkpoint. Transient failures are retried with exponential backoff up to
a fixed bound and then escalated to the analyst (Blocked). Agents only read and calculate; approval is a person's
act with a personal key and binds the exact plan hash (R08). Nothing is written to any source system here.
"""
from __future__ import annotations

import hashlib
import os
import re
import time
import uuid
from decimal import Decimal
from typing import Any, Callable

from . import change, change_solver
from .change_analysis import RULES

STEPS = ["Intake", "Snapshot", "ImpactAnalysis", "RiskAssessment", "ScenarioSolve", "ConflictReview", "Validation"]
AGENTS = {"Intake": "Supervisor", "Snapshot": "Change", "ImpactAnalysis": "BOM impact", "RiskAssessment": "Supplier intelligence",
          "ScenarioSolve": "Scenario", "ConflictReview": "Conflict", "Validation": "Verification"}
MAX_RETRIES = int(os.environ.get("CI_WORKFLOW_MAX_RETRIES", "3"))
BACKOFF_SECONDS = float(os.environ.get("CI_WORKFLOW_BACKOFF_SECONDS", "0.5"))
MAX_REVISIONS = int(os.environ.get("CI_WORKFLOW_MAX_REVISIONS", "2"))
DEFAULT_KINDS = ["fixed-date", "use-up", "optimized"]
TRANSIENT = (OSError, TimeoutError, ConnectionError)

# Test and drill hook: step name -> callable raising before the step runs. Never set in production.
FAULTS: dict[str, Callable[[], None]] = {}
_sleep = time.sleep


class TransientStepError(RuntimeError):
    """A failure worth retrying (source unavailable, timeout)."""


class StaleBaseline(RuntimeError):
    """The plan hash recomputed from current data differs from the submitted one."""


# ---------------------------------------------------------------- persistence

def _all() -> list[dict[str, Any]]:
    return change._state().get("workflows", [])


def _put(workflow: dict[str, Any]) -> None:
    state = change._state()
    state.setdefault("workflows", [])
    state["workflows"] = [w for w in state["workflows"] if w["id"] != workflow["id"]] + [workflow]
    state["workflows"] = state["workflows"][-100:]
    workflow["updated_at"] = change._now()
    change._save(state)


def get_workflow(workflow_id: str) -> dict[str, Any]:
    match = next((w for w in _all() if w["id"] == workflow_id), None)
    if match is None:
        raise LookupError(f"Unknown workflow: {workflow_id}")
    return match


def list_workflows(limit: int = 20) -> list[dict[str, Any]]:
    return [{k: w[k] for k in ("id", "change_order", "sites", "state", "created_at", "updated_at", "requested_by")}
            for w in reversed(_all()[-limit:])]


def _event(workflow, kind, **detail):
    workflow["history"].append({"at": change._now(), "kind": kind, "state": workflow["state"], **detail})
    workflow["history"] = workflow["history"][-200:]


def _transition(workflow, state, **detail):
    previous = workflow["state"]
    workflow["state"] = state
    _event(workflow, "transition", **{"from": previous, **detail})


def fingerprint() -> str:
    return hashlib.sha256(change.DATA_FILE.read_bytes()).hexdigest()


# ---------------------------------------------------------------- steps

def _intake(ds, wf):
    data = change.load_data()
    eco = change_solver._eco(data, wf["change_order"])
    known = {s["id"] for s in data["sites"]}
    unknown = [s for s in wf["sites"] if s not in known]
    if unknown:
        raise ValueError(f"Unknown site(s): {', '.join(unknown)}")
    return {"title": eco["title"], "state": eco["state"], "triggered_by": eco.get("triggered_by", []),
            "affected_items": [i["id"] for i in eco["affected_items"]]}


def _snapshot(ds, wf):
    data = change.load_data()
    return {"snapshot_id": data["dataset"]["id"] + "@" + data["dataset"]["version"], "as_of": data["dataset"]["as_of"],
            "fingerprint": fingerprint(), "evidence_mode": data["dataset"]["evidence_mode"]}


def _impact(ds, wf):
    run = change.create_run(ds, eco_id=wf["change_order"], event_id=None, sites=wf["sites"] or None, requested_by=wf["requested_by"])
    result = run["result"]
    return {"run": run["id"], "complete": run["complete"], "missing": result["missing"][:20],
            "items": [{"id": i["id"], "old": f"{i['old'].get('definition')}@{i['old'].get('revision')}", "new": f"{i['new'].get('definition')}@{i['new'].get('revision')}",
                       "where_used_total": (i.get("graph_impact") or {}).get("total"), "affected_baselines": len(i.get("affected_baselines") or []),
                       "ontology_class": i["old"].get("class"), "name": i["old"].get("name"),
                       "platforms": sorted((i.get("graph_impact") or {}).get("platforms") or [])[:10]}
                      for i in result["affected_items"]]}


def _risk(ds, wf):
    run = change.get_run(wf["steps"]["ImpactAnalysis"]["output"]["run"])
    rules = run["result"]["rules"]
    return {"release_recommendation": rules["release_recommendation"], "counts": rules["counts"],
            "findings": [{"rule": r["rule"], "outcome": r["outcome"], "explanation": r["explanation"], "evidence": r["evidence"][:5]}
                         for r in rules["rules"] if r["outcome"] in ("FAIL", "UNKNOWN")]}


def _submittable(scenario) -> list[str]:
    reasons = []
    if scenario["solver_status"] in ("INFEASIBLE", "TIMEOUT_NO_SOLUTION"):
        reasons.append(f"solver status {scenario['solver_status']}")
    if scenario["solver_status"] == "FEASIBLE" and Decimal(scenario["optimality_gap"] or "1") > change_solver.MAX_GAP:
        reasons.append("optimality gap above limit")
    if not scenario["cost_known"]:
        reasons.append("unknown cost")
    if scenario["violated_constraints"]:
        reasons.append("violated constraints: " + ", ".join(scenario["violated_constraints"]))
    reasons += [f"{r['rule']} {r['outcome']}" for r in scenario["rules"] if r["outcome"] != "PASS"]
    return reasons


def _rank(scenarios, excluded):
    candidates = [s for s in scenarios if s["id"] not in excluded]
    return sorted(candidates, key=lambda s: (bool(_submittable(s)), Decimal(s["cost_total"]["amount"]) if s["cost_known"] else Decimal("Infinity"), s["kind"]))


def _solve(ds, wf):
    existing = wf["steps"].get("ScenarioSolve", {}).get("output")
    if existing:  # a revision re-ranks the solved set; solving again would give the same deterministic answer
        ids = existing["scenarios"]
    else:
        run = change.get_run(wf["steps"]["ImpactAnalysis"]["output"]["run"])
        ids = [s["id"] for s in change_solver.solve(ds, run, wf["kinds"], None, f"agent:{wf['id']}")]
    scenarios = [change_solver.get_scenario(i) for i in ids]
    ranked = _rank(scenarios, set(wf["excluded"]))
    if not ranked:
        raise ValueError("Every scenario was excluded by conflict review.")
    return {"scenarios": ids, "recommended": ranked[0]["id"], "revision": wf["revisions"],
            "options": [{"id": s["id"], "kind": s["kind"], "status": s["solver_status"], "cost": s["cost_total"]["amount"],
                         "effectivity": s["effectivity_by_site"], "blockers": _submittable(s)} for s in scenarios]}


def conflicts_for(data, eco_id, scenario) -> list[dict[str, Any]]:
    """Other change orders that replace the same old part at the same site with a different cutover."""
    eco = change_solver._eco(data, eco_id)
    olds = {(i["old"]["definition"], i["old"]["revision"]) for i in eco["affected_items"]}
    out = []
    for other in data["change_orders"]:
        if other["id"] == eco_id:
            continue
        for item in other["affected_items"]:
            if (item["old"]["definition"], item["old"]["revision"]) not in olds:
                continue
            for eff in item["effectivity"]:
                ours = scenario["effectivity_by_site"].get(eff["site"])
                if ours is None or ours == eff["from"]:
                    continue
                out.append({"change_order": other["id"], "state": other["state"], "site": eff["site"],
                            "part": f"{item['old']['definition']}@{item['old']['revision']}", "their_cutover": eff["from"], "our_cutover": ours,
                            "severity": "revise" if ours > eff["from"] else "coordinate",
                            "explanation": (f"{other['id']} cuts {item['old']['definition']} over at {eff['site']} on {eff['from']}, before this plan's "
                                            f"{ours}; the old stock this plan uses up would already be superseded.") if ours > eff["from"] else
                                           (f"{other['id']} cuts the same part over at {eff['site']} on {eff['from']}, after this plan's {ours}; "
                                            "the CCB should coordinate both effectivities.")})
    return out


def _conflict(ds, wf):
    data = change.load_data()
    chosen = change_solver.get_scenario(wf["steps"]["ScenarioSolve"]["output"]["recommended"])
    found = conflicts_for(data, wf["change_order"], chosen)
    revise = [c for c in found if c["severity"] == "revise"]
    if revise and wf["revisions"] < MAX_REVISIONS:
        return {"scenario": chosen["id"], "conflicts": found, "decision": "revise",
                "reason": f"Cutover after a competing NPI change order at {', '.join(sorted({c['site'] for c in revise}))}"}
    return {"scenario": chosen["id"], "conflicts": found,
            "decision": "unresolved" if revise else "accept",
            "reason": f"Revision limit of {MAX_REVISIONS} reached; the analyst must resolve the conflict." if revise else
                      ("No conflicting NPI change orders." if not found else "Conflicts need CCB coordination but do not invalidate the plan.")}


def _validate(ds, wf):
    scenario = change_solver.get_scenario(wf["steps"]["ScenarioSolve"]["output"]["recommended"])
    checks = []
    for entry in scenario["entries"]:
        plan = entry["plan"]
        if not plan:
            checks.append({"check": "plan", "site": entry["site"], "passed": False, "detail": "No plan for this site."})
            continue
        conserved = bool((plan.get("conservation") or {}).get("balanced"))
        checks.append({"check": "quantity conservation", "site": entry["site"], "passed": conserved,
                       "detail": "Every bucket's pool is fully allocated." if conserved else "Allocations do not balance the pool."})
        checks.append({"check": "cost known", "site": entry["site"], "passed": plan["cost_known"],
                       "detail": "All rates evidenced." if plan["cost_known"] else "Unknown: " + ", ".join(plan["unknowns"])})
    blockers = _submittable(scenario)
    conflict = wf["steps"]["ConflictReview"]["output"]
    if conflict["decision"] == "unresolved":
        blockers.append("unresolved NPI change order conflict")
    usable = any(e["plan"] for e in scenario["entries"])
    open_findings = [f"{f['rule']} {f['outcome']}" for f in wf["steps"]["RiskAssessment"]["output"]["findings"]]
    return {"scenario": scenario["id"], "version": scenario["version"], "checks": checks, "submittable": not blockers,
            "blockers": blockers, "usable": usable, "open_findings": open_findings}


RUNNERS = {"Intake": _intake, "Snapshot": _snapshot, "ImpactAnalysis": _impact, "RiskAssessment": _risk,
           "ScenarioSolve": _solve, "ConflictReview": _conflict, "Validation": _validate}


# ---------------------------------------------------------------- engine

def start(ds, change_order: str, sites: list[str] | None, actor: str, kinds: list[str] | None = None) -> dict[str, Any]:
    workflow = {"id": "WF-" + uuid.uuid4().hex[:10], "change_order": change_order, "sites": sites or [], "kinds": kinds or DEFAULT_KINDS,
                "requested_by": actor, "created_at": change._now(), "state": "Intake", "steps": {}, "history": [],
                "revisions": 0, "excluded": [], "limits": {"max_retries": MAX_RETRIES, "max_revisions": MAX_REVISIONS},
                "blocked": None, "approval": None}
    _event(workflow, "created", actor=actor)
    _put(workflow)
    return advance(ds, workflow["id"])


def _run_step(ds, workflow, step):
    record = workflow["steps"].setdefault(step, {"agent": AGENTS[step], "attempts": 0})
    record.pop("error", None)
    for attempt in range(MAX_RETRIES + 1):
        record["attempts"] += 1
        record["started_at"] = change._now()
        try:
            if step in FAULTS:
                FAULTS[step]()
            output = RUNNERS[step](ds, workflow)
        except (TransientStepError, *TRANSIENT) as exc:
            record["error"] = f"{type(exc).__name__}: {exc}"
            _event(workflow, "retry" if attempt < MAX_RETRIES else "retries_exhausted", step=step, attempt=attempt + 1, error=record["error"])
            _put(workflow)
            if attempt < MAX_RETRIES:
                _sleep(BACKOFF_SECONDS * (2 ** attempt))
                continue
            return False, f"{step} failed after {MAX_RETRIES + 1} attempts ({record['error']}); escalated to the analyst."
        except (ValueError, LookupError, PermissionError) as exc:
            record["error"] = str(exc)
            return False, f"{step}: {exc}"
        except Exception as exc:  # an unexpected failure blocks the run with a reason instead of leaving it half-advanced
            record["error"] = f"{type(exc).__name__}: {exc}"
            return False, f"{step} failed unexpectedly ({type(exc).__name__}); the analyst must review the run before retrying."
        record.update(output=output, completed_at=change._now())
        record.pop("error", None)
        return True, None
    return False, "unreachable"


def advance(ds, workflow_id: str) -> dict[str, Any]:
    """Run or resume from the first step without a checkpoint; stop at AnalystReview or Blocked."""
    workflow = get_workflow(workflow_id)
    if workflow["state"] not in STEPS and workflow["state"] != "Blocked":
        return sync(workflow_id)
    if workflow["state"] == "Blocked" and workflow["blocked"]["step"] == "WriteBack":
        raise ValueError("Write-back resumes only with a new transfer request by an authorized person, using the same idempotency key.")
    if workflow["state"] == "Blocked":
        _event(workflow, "resume", step=workflow["blocked"]["step"])
        workflow["state"] = workflow["blocked"]["step"]
        workflow["blocked"] = None
    while workflow["state"] in STEPS:
        step = workflow["state"]
        if "completed_at" not in workflow["steps"].get(step, {}):
            ok, reason = _run_step(ds, workflow, step)
            if not ok:
                workflow["blocked"] = {"step": step, "reason": reason, "at": change._now()}
                _transition(workflow, "Blocked", reason=reason)
                _put(workflow)
                return workflow
            _event(workflow, "checkpoint", step=step)
            _put(workflow)  # durable checkpoint before the next step
        if step == "ConflictReview" and workflow["steps"][step]["output"]["decision"] == "revise":
            workflow["revisions"] += 1
            workflow["excluded"].append(workflow["steps"][step]["output"]["scenario"])
            for again in ("ScenarioSolve", "ConflictReview", "Validation"):
                record = workflow["steps"].get(again, {})
                record.pop("completed_at", None)
                record["attempts"] = 0  # retries are bounded per pass; the revision count bounds the passes
            _transition(workflow, "ScenarioSolve", revision=workflow["revisions"], reason=workflow["steps"][step]["output"]["reason"])
            _put(workflow)
            continue
        if step == "Validation" and not workflow["steps"][step]["output"]["usable"]:
            reason = "No site has a plan; the analyst must change scope or data."
            workflow["blocked"] = {"step": step, "reason": reason, "at": change._now()}
            _transition(workflow, "Blocked", reason=reason)
            _put(workflow)
            return workflow
        following = STEPS[STEPS.index(step) + 1] if step != STEPS[-1] else "AnalystReview"
        _transition(workflow, following)
        _put(workflow)
    if workflow["state"] == "AnalystReview":
        workflow["scenario"] = workflow["steps"]["Validation"]["output"]["scenario"]
        _put(workflow)
    return sync(workflow_id)


def resnapshot(ds, workflow, reason):
    for step in STEPS[1:]:
        workflow["steps"].pop(step, None)
    workflow.update(revisions=0, excluded=[], scenario=None)
    _transition(workflow, "Snapshot", reason=reason)
    _put(workflow)


def sync(workflow_id: str) -> dict[str, Any]:
    """Derive the review states from the scenario's submissions and approvals."""
    workflow = get_workflow(workflow_id)
    if workflow["state"] not in ("AnalystReview", "CCBReview", "Approved") or not workflow.get("scenario"):
        return workflow
    scenario = change_solver.get_scenario(workflow["scenario"])
    latest = scenario.get("submissions", [])[-1] if scenario.get("submissions") else None
    target = "AnalystReview"
    if latest and latest["status"] == "submitted":
        target = "CCBReview"
    elif latest and latest["status"] == "approved":
        target = "Approved"
    if target != workflow["state"]:
        _transition(workflow, target, scenario_version=scenario["version"], submission=(latest or {}).get("plan_hash"))
        _put(workflow)
    return workflow


# ---------------------------------------------------------------- R08 and CCB

def r08(scenario) -> dict[str, Any]:
    approved = [s for s in scenario.get("submissions", []) if s.get("approval")]
    rule = {"rule": "R08", "statement": RULES["R08"]}
    if not approved:
        return {**rule, "outcome": "NOT_YET_APPLICABLE", "explanation": "No CCB approval yet.", "evidence": []}
    last = approved[-1]
    if last["status"] == "approved" and last["version"] == scenario["version"]:
        return {**rule, "outcome": "PASS", "explanation": f"Approval binds plan {last['plan_hash'][:12]} of version {last['version']}.",
                "evidence": [last["plan_hash"]]}
    return {**rule, "outcome": "FAIL", "explanation": "The plan changed after approval; the approval no longer applies and re-approval is required.",
            "evidence": [f"approved {last['plan_hash'][:12]} (version {last['version']}), now version {scenario['version']}"]}


def decide(ds, scenario_id: str, decision: str, plan_hash_value: str, reviewer: str, reason: str, initiator: str | None = None,
           accept_findings: bool = False) -> dict[str, Any]:
    if initiator == "agent":
        raise PermissionError("Agents cannot approve or reject; a CCB member decides with a personal key.")
    if decision not in ("approve", "reject"):
        raise ValueError("Decision must be approve or reject.")
    scenario = change_solver.get_scenario(scenario_id)
    pending = [s for s in scenario.get("submissions", []) if s["status"] == "submitted"]
    if not pending:
        raise LookupError("There is no submitted plan awaiting a CCB decision.")
    submission = pending[-1]
    if plan_hash_value != submission["plan_hash"]:
        raise StaleBaseline("The plan hash does not match the submitted plan; reload and review the current submission.")
    workflow = next((w for w in _all() if w.get("scenario") == scenario_id), None)
    findings = (workflow or {}).get("steps", {}).get("Validation", {}).get("output", {}).get("open_findings", [])
    if decision == "approve" and findings and not accept_findings:
        raise PermissionError("Open analysis findings must be explicitly accepted before approval: " + ", ".join(findings))
    if decision == "approve":
        data = change.load_data()
        current = change_solver.plan_hash(change_solver.canonical_plan(change_solver._eco(data, scenario["change_order"]), scenario, data))
        fresh = workflow is None or workflow["steps"].get("Snapshot", {}).get("output", {}).get("fingerprint") == fingerprint()
        if current != submission["plan_hash"] or submission["version"] != scenario["version"] or not fresh:
            submission["status"] = "invalidated"
            submission["invalidated"] = {"at": change._now(), "reason": "baseline changed", "recomputed_hash": current}
            change_solver._store(scenario)
            if workflow:
                resnapshot(ds, workflow, "Plan hash recomputed from current data differs from the submitted plan.")
            raise StaleBaseline("The plan recomputed from current data differs from the submitted plan; the run returns to Snapshot for re-analysis.")
    submission["status"] = "approved" if decision == "approve" else "rejected"
    submission["approval"] = {"decision": decision, "reviewer": reviewer, "reason": reason, "at": change._now(), "plan_hash": submission["plan_hash"],
                              "accepted_findings": findings if decision == "approve" else []}
    change_solver._store(scenario)
    if workflow:
        _event(workflow, "ccb_decision", decision=decision, reviewer=reviewer, plan_hash=submission["plan_hash"])
        _put(workflow)
        sync(workflow["id"])
    return {**submission["approval"], "scenario": scenario_id, "version": scenario["version"], "status": submission["status"]}


def check_writeback(ds, workflow_id: str) -> dict[str, Any]:
    """Approved -> WriteBack needs a fresh baseline; otherwise the run returns to Snapshot. Write-back itself is Phase 5."""
    workflow = sync(workflow_id)
    if workflow["state"] != "Approved":
        raise ValueError(f"The workflow is in {workflow['state']}, not Approved.")
    if workflow["steps"]["Snapshot"]["output"]["fingerprint"] != fingerprint():
        scenario = change_solver.get_scenario(workflow["scenario"])
        for s in scenario["submissions"]:
            if s["status"] == "approved":
                s["status"] = "invalidated"
                s["invalidated"] = {"at": change._now(), "reason": "baseline changed after approval"}
        change_solver._store(scenario)
        resnapshot(ds, workflow, "Baseline changed after approval.")
        return {"ready": False, "state": "Snapshot", "reason": "The baseline changed after approval; re-analysis and re-approval are required."}
    return {"ready": True, "state": "Approved", "reason": "Baseline is fresh. Controlled write-back is delivered in Phase 5; nothing was written."}


# ---------------------------------------------------------------- evidence-cited briefing

CITATION = re.compile(r"\[(E\d+)\]")


def briefing(workflow_id: str) -> dict[str, Any]:
    workflow = sync(workflow_id)
    steps = {k: v.get("output") for k, v in workflow["steps"].items()}
    evidence, claims = [], []

    def cite(kind, ref, detail):
        evidence.append({"id": f"E{len(evidence) + 1}", "kind": kind, "ref": ref, "detail": detail})
        return evidence[-1]["id"]

    if steps.get("Snapshot"):
        e = cite("snapshot", steps["Snapshot"]["snapshot_id"], f"Data as of {steps['Snapshot']['as_of']} ({steps['Snapshot']['evidence_mode']}).")
        claims.append({"text": f"Analysis uses snapshot {steps['Snapshot']['snapshot_id']} as of {steps['Snapshot']['as_of']}.", "evidence": [e]})
    if steps.get("ImpactAnalysis"):
        impact = steps["ImpactAnalysis"]
        e = cite("analysis_run", impact["run"], f"{len(impact['items'])} affected item(s); complete={impact['complete']}.")
        claims.append({"text": f"Impact analysis {impact['run']} resolved {len(impact['items'])} affected item(s)" +
                               ("." if impact["complete"] else f" with {len(impact['missing'])} missing input(s)."), "evidence": [e]})
        for item in impact["items"]:
            if item.get("where_used_total") is None:
                continue
            e = cite("ontology", f"{item['old']} -> {item['new']}",
                     f"{item.get('name') or item['old']} is a {item.get('ontology_class') or 'part'} in the product ontology; used in {item['where_used_total']} "
                     f"product structure path(s) across {', '.join(item.get('platforms') or []) or 'no platform'}; {item['affected_baselines']} golden baseline(s) to reassess.")
            claims.append({"text": f"{item['old']} ({item.get('ontology_class') or 'part'}) is used in {item['where_used_total']} structure path(s); "
                                   f"{item['affected_baselines']} golden baseline(s) need reassessment.", "evidence": [e]})
    if steps.get("RiskAssessment"):
        for finding in steps["RiskAssessment"]["findings"]:
            e = cite("rule", finding["rule"], finding["explanation"])
            claims.append({"text": f"{finding['rule']} is {finding['outcome']}: {finding['explanation']}", "evidence": [e]})
    if steps.get("ScenarioSolve"):
        solve = steps["ScenarioSolve"]
        for option in solve["options"]:
            e = cite("scenario", option["id"], f"{option['kind']}: {option['status']}, cost {option['cost']}, effectivity {option['effectivity']}.")
            if option["id"] == solve["recommended"]:
                claims.append({"text": f"Recommended: {option['kind']} scenario costing {option['cost'] or 'unknown'} with effectivity " +
                                       ", ".join(f"{k} {v}" for k, v in option["effectivity"].items()) + ".", "evidence": [e]})
    if steps.get("ConflictReview"):
        for conflict in steps["ConflictReview"]["conflicts"]:
            e = cite("change_order", conflict["change_order"], conflict["explanation"])
            claims.append({"text": conflict["explanation"], "evidence": [e]})
        if workflow["revisions"]:
            claims.append({"text": f"Conflict review revised the recommendation {workflow['revisions']} time(s).",
                           "evidence": [x["id"] for x in evidence if x["kind"] == "change_order"][:3]})
    if steps.get("Validation"):
        v = steps["Validation"]
        e = cite("validation", v["scenario"], "; ".join(f"{c['site']} {c['check']}: {'pass' if c['passed'] else 'fail'}" for c in v["checks"]))
        claims.append({"text": ("Verification passed; the plan can be submitted to the CCB" +
                                (f", which must explicitly accept the open findings ({', '.join(v['open_findings'])})." if v["open_findings"] else ".")) if v["submittable"] else
                               "Not submittable: " + "; ".join(v["blockers"]) + ".", "evidence": [e] + [x["id"] for x in evidence if x["kind"] == "rule"]})
    claims = [c for c in claims if c["evidence"]]
    text = " ".join(f"{c['text']} " + "".join(f"[{i}]" for i in c["evidence"]) for c in claims)
    return {"workflow": workflow["id"], "state": workflow["state"], "claims": claims, "evidence": evidence,
            "narrative": {"source": "deterministic", "text": text}}


def check_narrative(text: str, evidence_ids: set[str]) -> list[str]:
    """Problems with an LLM narrative: every sentence must cite, and every citation must exist."""
    problems = []
    cited = set(CITATION.findall(text or ""))
    if not cited:
        problems.append("The narrative cites no evidence.")
    unknown = sorted(cited - evidence_ids)
    if unknown:
        problems.append("Unknown citations: " + ", ".join(unknown))
    for sentence in re.split(r"(?<=[.!?])\s+", (text or "").strip()):
        if sentence and len(sentence) > 20 and not CITATION.search(sentence):
            problems.append(f"Uncited sentence: {sentence[:80]}")
            break
    return problems


# ---------------------------------------------------------------- GenAI recommendation agent

def recommendation_context(workflow_id: str) -> dict[str, Any]:
    """What the recommendation agent may see: the cited evidence and the scenario options, nothing else."""
    brief = briefing(workflow_id)
    workflow = get_workflow(workflow_id)
    solve = workflow["steps"]["ScenarioSolve"]["output"]
    return {"workflow": workflow_id, "change_order": workflow["change_order"], "evidence": brief["evidence"],
            "options": solve["options"], "engine_choice": solve["recommended"],
            "conflicts": workflow["steps"]["ConflictReview"]["output"]["conflicts"], "set_aside_by_conflict_review": workflow["excluded"],
            "open_findings": workflow["steps"]["Validation"]["output"].get("open_findings", [])}


def apply_recommendation(workflow_id: str, proposal: dict[str, Any] | None, model: dict[str, Any], error: str | None = None) -> dict[str, Any]:
    """Gate the agent's proposal: a listed, submittable scenario, and every reason cites existing evidence."""
    workflow = get_workflow(workflow_id)
    if workflow["state"] != "AnalystReview":
        raise ValueError(f"The workflow is in {workflow['state']}; the agent recommends only during analyst review.")
    context = recommendation_context(workflow_id)
    ids = {e["id"] for e in context["evidence"]}
    options = {o["id"]: o for o in context["options"]}
    problems = [error] if error else []
    proposal = proposal if isinstance(proposal, dict) else {}
    pick = proposal.get("scenario")
    reasons = proposal.get("rationale") if isinstance(proposal.get("rationale"), list) else []
    if not error:
        if pick not in options:
            problems.append(f"Proposed scenario {pick!r} is not one of the solved options.")
        elif pick in workflow["excluded"]:
            problems.append(f"Proposed scenario {pick} was set aside by conflict review: its cutover falls after a competing NPI change order.")
        elif options[pick]["blockers"] and any(not o["blockers"] for o in options.values()):
            problems.append(f"Proposed scenario {pick} is not submittable ({'; '.join(options[pick]['blockers'])}) while a submittable one exists.")
        if not reasons:
            problems.append("The proposal gives no reasons.")
        for reason in reasons:
            cited = reason.get("evidence") if isinstance(reason, dict) else None
            if not cited or not isinstance(cited, list):
                problems.append(f"Uncited reason: {str(reason)[:80]}")
            elif set(cited) - ids:
                problems.append("Unknown evidence: " + ", ".join(sorted(set(cited) - ids)))
    accepted = not problems
    record = {"at": change._now(), "model": model, "accepted": accepted, "problems": problems,
              "proposed": pick, "engine_choice": context["engine_choice"],
              "agrees_with_engine": pick == context["engine_choice"],
              "rationale": [{"text": str(r.get("text", ""))[:600], "evidence": [i for i in r.get("evidence", []) if i in ids]} for r in reasons if isinstance(r, dict)][:8],
              "ccb_attention": [str(x)[:300] for x in (proposal.get("ccb_attention") or [])][:6] if isinstance(proposal.get("ccb_attention"), list) else []}
    if accepted and pick != workflow["scenario"]:
        record["previous"] = workflow["scenario"]
        workflow["scenario"] = pick
    record["final"] = workflow["scenario"]
    workflow["agent_recommendation"] = record
    _event(workflow, "agent_recommendation", accepted=accepted, proposed=pick, final=workflow["scenario"], model=model.get("name"))
    _put(workflow)
    return record
