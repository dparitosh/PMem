"""Module-owned rule viewer: choose a configuration, run the staged rule engine, see parametric explanations.

  python -m computer_oem_npi.viewer [--port 8190]

Configuration checks are read-only over the module dataset. Rule proposals and decisions require the caller's
personal project approval key (header X-Approval-Key), verified by the application's own approval-role check;
the recorded author or approver is the verified project member, never a free-text name.
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from . import governance, rules, solver
from .model import Dataset

app = FastAPI(title="Computer OEM NPI rule viewer", version="1.0.0")
DS = Dataset.load()
PAGE = Path(__file__).with_name("viewer.html")


class Proposal(BaseModel):
    text: str = Field(min_length=5, max_length=600)


class Decision(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    reason: str = Field(min_length=3, max_length=400)


def verified_member(key: str | None, role: str) -> str:
    """Verify a personal approval key with the application's project approval roles; return the display name."""
    if not key:
        raise HTTPException(401, "Enter your personal project approval key.")
    governance._llm_environment()  # loads the application's settings (database and project scope) into this process
    from backend.depo_platform import project_approval
    subject = project_approval._personal_actor(key, role)  # raises 403 when invalid, expired or not in the role
    member = next((m for m in project_approval.directory() or [] if m["subject"] == subject), None)
    return (member or {}).get("display_name") or subject


class Request(BaseModel):
    platform: str = Field(max_length=64)
    market: str = Field(max_length=64)
    selection: list[str] = Field(max_length=64)
    evaluation_date: str = Field(default="2026-11-30", pattern=r"^\d{4}-\d{2}-\d{2}$")


def _class_tree() -> list[dict]:
    names = sorted(DS.class_closure)
    return [{"class": n, "parents": DS.class_parents(n)} for n in names]


@app.get("/", response_class=HTMLResponse)
def page() -> str:
    return PAGE.read_text(encoding="utf-8")


@app.get("/api/model")
def model() -> dict[str, Any]:
    defs = DS.definitions
    platforms = []
    for p in DS.raw["platforms"]:
        platforms.append({**{k: p[k] for k in ("id", "class", "name", "revision", "family")},
                          "domains": [{**{k: d[k] for k in ("id", "label", "min", "max")},
                                       "options": [{**o, "definition_name": defs[o["definition"]]["name"],
                                                    "definition_class": defs[o["definition"]]["class"],
                                                    "definition_revision": defs[o["definition"]]["revision"],
                                                    "attributes": defs[o["definition"]].get("attributes", {})} for o in d["options"]]}
                                      for d in p["domains"]],
                          "constraints": p.get("constraints", []),
                          "golden": [g for g in DS.raw["golden_baselines"] if g["platform"] == p["id"]]})
    return {"dataset": DS.raw["dataset"], "markets": DS.raw["markets"], "platforms": platforms,
            "rules": governance.effective_rules(DS)["rules"], "stages": rules.stages(governance.effective_dataset(DS)), "gate": DS.rules["gate_policy"], "classes": _class_tree()}


@app.post("/api/assess")
def assess(req: Request) -> dict[str, Any]:
    if req.platform not in DS.platforms or req.market not in {m["id"] for m in DS.raw["markets"]}:
        raise HTTPException(422, "Unknown platform or market")
    options = DS.options(req.platform)
    if any(o not in options for o in req.selection):
        raise HTTPException(422, "Selection contains options that are not defined on this platform")
    ds = governance.effective_dataset(DS)
    explained = solver.explain(DS, req.platform, req.selection, req.market)
    result = rules.assess(ds, platform_id=req.platform, selection=req.selection, market=req.market, evaluation_date=req.evaluation_date)
    # Recommendation: for each domain touched by a violation, the feasible alternatives with every other choice kept.
    repairs = []
    if not explained["feasible"]:
        by_domain: dict[str, list[str]] = {}
        for o in req.selection:
            by_domain.setdefault(options[o]["domain"], []).append(o)
        touched = {options[o]["domain"] for v in explained["violations"] for o in v.get("options", []) if o in options}
        touched |= {d["id"] for d in DS.platform(req.platform)["domains"]
                    for c in DS.platform(req.platform).get("constraints", []) if c.get("type") == "numeric_compare"
                    for side in ("left", "right") if d["id"] in c[side].get("domains", [])
                    and any(v["constraint"] == c["id"] for v in explained["violations"])}
        for domain in sorted(touched):
            fixed = {d: v for d, v in by_domain.items() if d != domain}
            found = solver.search(DS, req.platform, req.market, fixed=fixed, limit=20)
            alternatives = sorted({tuple(o for o in sel if options[o]["domain"] == domain) for sel in found["feasible"]})
            repairs.append({"domain": domain, "current": by_domain.get(domain, []), "feasible_choices": [list(a) for a in alternatives]})
    # Combined repair: let all conflicting domains change together, ranked by the fewest changed choices.
    combined = []
    if not explained["feasible"] and repairs:
        free = {r["domain"] for r in repairs}
        fixed = {d: v for d, v in by_domain.items() if d not in free}
        found = solver.search(DS, req.platform, req.market, fixed=fixed, limit=200)["feasible"]
        current = set(req.selection)
        ranked = sorted(found, key=lambda sel: (len(set(sel) - current), sel))
        kept: list[list[str]] = []
        for sel in ranked:  # keep only minimal fixes: drop any whose changes contain another fix's changes
            delta = set(sel) - current
            if not any((set(k) - current) <= delta for k in kept):
                kept.append(sel)
        for sel in kept[:3]:
            changes = [{"domain": d, "from": by_domain.get(d, []), "to": [o for o in sel if options[o]["domain"] == d]}
                       for d in sorted(free) if sorted(o for o in sel if options[o]["domain"] == d) != sorted(by_domain.get(d, []))]
            combined.append({"selection": sel, "changes": changes})
    space = solver.search(DS, req.platform, req.market, limit=1000)["count"]
    return {"explanation": explained, "assessment": result, "repairs": repairs, "combined_repairs": combined, "feasible_space": space}


@app.post("/api/identity")
def identity(x_approval_key: str | None = Header(default=None)) -> dict[str, Any]:
    """Confirm who a personal key belongs to, without storing it."""
    return {"display_name": verified_member(x_approval_key, "evidence_reviewer")}


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "service": "computer-oem-npi", "rules": len(governance.effective_rules(DS)["rules"])}


@app.get("/api/rules")
def rule_catalog() -> dict[str, Any]:
    registry = governance.effective_rules(DS)
    state = governance.load()

    def describe(c: dict) -> str:
        kind = c["type"]
        if kind == "attribute_equal":
            return f"attribute_equal({c['attribute']}: {' = '.join(c['domains'])})"
        if kind == "capacity":
            return f"capacity(sum consumes.{c['resource']} <= sum provides.{c['resource']}{', N+1' if c.get('redundancy') else ''})"
        if kind == "version_range":
            return f"version_range({' , '.join(c['source_domains'])}.version_requirements -> {' , '.join(c['target_domains'])}.revision)"
        if kind == "numeric_compare":
            return (f"numeric_compare({c['left'].get('label')} {c['op']} {c.get('factor', 1)} x {c['right'].get('label')} [{c.get('unit', '')}])")
        if kind == "requires":
            return f"requires({c['if_option']} -> any of {c['requires_any']})"
        return kind
    for rule in registry["rules"]:
        rule["expressions"] = [f"{p['id']}: {describe(c)}" for p in DS.raw["platforms"] for c in p.get("constraints", []) if c.get("rule") == rule["id"]]
    return {"taxonomy": registry.get("taxonomy", {}), "rules": registry["rules"], "stages": registry["stages"],
            "proposals": list(reversed(state["proposals"])), "audit": list(reversed(state["audit"]))[:30]}


@app.post("/api/rules/propose")
def propose(body: Proposal, x_approval_key: str | None = Header(default=None)) -> dict[str, Any]:
    author = verified_member(x_approval_key, "evidence_reviewer")
    try:
        return governance.propose(body.text, author)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:  # model unavailable: say so, never fabricate a rule
        raise HTTPException(503, f"Rule drafting is unavailable: {type(exc).__name__}") from exc


@app.post("/api/rules/{proposal_id}/decision")
def decide(proposal_id: str, body: Decision, x_approval_key: str | None = Header(default=None)) -> dict[str, Any]:
    approver = verified_member(x_approval_key, "decision_reviewer")
    try:
        return governance.decide(proposal_id, approver, body.decision, body.reason)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


def main() -> None:
    import uvicorn
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8190)
    args = parser.parse_args()
    import os
    host = os.environ.get("COEM_HOST", "127.0.0.1")  # loopback by default; publish only through the customer gateway
    uvicorn.run(app, host=host, port=int(os.environ.get("COEM_PORT", args.port)), log_level="warning")


if __name__ == "__main__":
    main()
