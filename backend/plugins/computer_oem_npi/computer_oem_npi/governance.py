"""Natural-language rule authoring governed as: propose (LLM) -> validate (deterministic) -> dry run -> human decision.

The language model only drafts a SWRL rule from a sentence. It never approves or executes anything.
Only rules approved by a named person join the executed registry. Every step is recorded with its inputs.
The governance store lives outside backend/ (data/computer-oem-npi/rule-governance.json by default).
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import os
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from rdflib import Graph

from . import export, golden, rules, swrl
from .model import MODULE_ROOT, Dataset

REPO = MODULE_ROOT.parents[2]
STORE = Path(os.environ.get("COEM_GOVERNANCE", REPO / "data" / "computer-oem-npi" / "rule-governance.json"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load() -> dict[str, Any]:
    if STORE.is_file():
        return json.loads(STORE.read_text(encoding="utf-8"))
    return {"proposals": [], "audit": []}


def save(state: dict[str, Any]) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    tmp.replace(STORE)


def ontology() -> Graph:
    return Graph().parse(export.ONTOLOGY_FILE, format="turtle")


# ---------------------------------------------------------------- language model drafting
def _llm_environment() -> str:
    """Use the application's configured provider without copying secrets anywhere."""
    env_file = REPO / ".env.local"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key, value)
    # Follow the platform provider (USE_LLM, Ollama by default) unless overridden.
    provider = (os.environ.get("COEM_LLM_PROVIDER") or os.environ.get("USE_LLM") or "ollama").strip().lower()
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    return provider


def _prompt(text: str, vocab: dict[str, set[str]], categories: list[str]) -> tuple[str, str]:
    system = (
        "You translate one engineering rule sentence into exactly one DL-safe SWRL rule for a computer OEM NPI module.\n"
        "Use ONLY these names. Classes: " + ", ".join(sorted(vocab["classes"])) + ".\n"
        "Object properties: " + ", ".join(sorted(vocab["object_properties"])) + ".\n"
        "Datatype properties: " + ", ".join(sorted(vocab["datatype_properties"])) + ".\n"
        "Builtins: " + ", ".join(sorted(vocab["builtins"])) + ".\n"
        "Syntax: Atom(?x) ^ property(?x, ?y) ^ swrlb:greaterThan(?v, 5) -> Head(?x). Every head variable must appear in a body class or property atom. "
        "No negation, no disjunction, no new individuals. String literals in double quotes.\n"
        "Examples:\n"
        "Sentence: A supplier notice that affects a definition used by a configuration impacts that configuration.\n"
        'Output: {"statement": "...", "category": "change", "swrl": "SupplierNotice(?n) ^ affectsDefinition(?n, ?d) ^ ResolvedConfiguration(?c) ^ hasComponent(?c, ?d) -> impactsConfiguration(?n, ?c)"}\n'
        "Sentence: A configuration with a failed finding is blocked.\n"
        'Output: {"statement": "...", "category": "gate", "swrl": "Finding(?f) ^ outcome(?f, \\"FAIL\\") ^ assessesConfiguration(?f, ?c) -> BlockedConfiguration(?c)"}\n'
        "Category must be one of: " + ", ".join(categories) + ".\n"
        'Return JSON only. If the sentence cannot be expressed with these names, return {"error": "<reason>"}.')
    return system, "Sentence: " + text.strip()


async def _ask(provider: str, system: str, prompt: str) -> str:
    """Draft through the application's provider layer (same configuration, validation and response checks)."""
    import httpx
    if provider == "ollama":
        from backend.agentic_service.local_llm import settings
        from backend.core.llm_runtime import load_ollama_interface
        from backend.core.ollama_auth import ollama_generation_route
        _, model, _, timeout, headers = settings()
        endpoint, operation = ollama_generation_route()
        runtime = await load_ollama_interface()
        body = {"model": model, "stream": False, "options": {"temperature": 0, "num_predict": 1200}}
        if operation == "generate":
            body.update(system=system, prompt=prompt)
        else:
            body["messages"] = runtime.prompt_messages(system, prompt)
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
            result = await runtime.OllamaRestRunnable(client=client, endpoint=endpoint, headers=headers).ainvoke(body)
        return runtime.native_content(result, operation)
    from backend.core.llm_providers import post_cloud_chat
    async with httpx.AsyncClient(timeout=90, trust_env=False) as client:
        result = await post_cloud_chat(client, provider, {"system": system, "prompt": prompt, "options": {"num_predict": 1200}})
    return str((result.get("message") or {}).get("content") or "")


def draft(text: str) -> dict[str, Any]:
    if not text or len(text) > 600:
        raise ValueError("Enter one rule sentence of at most 600 characters.")
    ds = Dataset.load()
    vocab = swrl.vocabulary(ontology())
    categories = sorted(ds.rules.get("taxonomy", {}).get("categories", {}))
    provider = _llm_environment()
    system, prompt = _prompt(text, vocab, categories)
    raw = asyncio.run(_ask(provider, system, prompt))
    match = re.search(r"\{.*\}", raw, re.S)
    parsed = json.loads(match.group(0)) if match else {"error": "The model did not return JSON."}
    model = (os.environ.get("ANTHROPIC_MODEL", "") if provider == "anthropic"
             else (os.environ.get("LLM_MODEL_NAME") or os.environ.get("OLLAMA_MODEL") or "") if provider == "ollama" else provider)
    return {"provider": provider, "model": model, "prompt_sha256": hashlib.sha256((system + prompt).encode()).hexdigest(),
            "raw_output": raw[:4000], "parsed": parsed}


# ---------------------------------------------------------------- deterministic checks
def dry_run(ds: Dataset, rule_text: str) -> dict[str, Any]:
    """Run approved SWRL rules plus the candidate over every Golden baseline with its findings, in isolation."""
    onto = ontology()
    candidate = swrl.parse(rule_text)
    approved = [swrl.parse(r["swrl"]) for r in effective_rules(ds)["rules"] if r.get("engine") == "swrl" and r.get("status") == "approved"]
    snaps = [golden.snapshot(ds, b) for b in ds.raw["golden_baselines"]]
    findings = {}
    for snap in snaps:
        result = rules.assess(ds, platform_id=snap["resolved"]["platform"], selection=[], market=snap["resolved"]["market"],
                              evaluation_date="2026-11-30", snapshot=snap)
        findings[snap["content_hash"]] = result["findings"]
    graph = export.to_graph(ds, snaps, findings=findings)
    result = swrl.run(approved + [candidate], graph, onto)
    short = lambda x: "a" if x.endswith("#type") else x.rsplit("/", 1)[-1]
    own = [i for i in result["inferred"] if i["rule"] == len(approved)]
    facts = [" ".join(short(x) for x in i["triple"]) + ("" if i["new"] else " (already known)") for i in own]
    return {"inferred_count": len(own), "new_count": sum(1 for i in own if i["new"]), "sample": facts[:8], "scope": [s["id"] for s in snaps]}


def propose(text: str, author: str) -> dict[str, Any]:
    if not author.strip():
        raise ValueError("Name the rule author.")
    ds = Dataset.load()
    drafted = draft(text)
    parsed = drafted["parsed"]
    record = {"id": "P-" + uuid.uuid4().hex[:8], "nl_text": text.strip(), "author": author.strip(), "created_at": _now(),
              "llm": {k: drafted[k] for k in ("provider", "model", "prompt_sha256", "raw_output")},
              "statement": parsed.get("statement") or text.strip(), "category": parsed.get("category"), "swrl": parsed.get("swrl"),
              "status": "draft", "validation": [], "dry_run": None, "decision": None}
    if parsed.get("error") or not parsed.get("swrl"):
        record["status"] = "not_expressible"
        record["validation"] = [parsed.get("error") or "No SWRL returned."]
    else:
        try:
            problems = swrl.validate(swrl.parse(parsed["swrl"]), swrl.vocabulary(ontology()))
        except ValueError as exc:
            problems = [str(exc)]
        if record["category"] not in ds.rules.get("taxonomy", {}).get("categories", {}):
            problems.append(f"Unknown category {record['category']!r}")
        record["validation"] = problems
        if problems:
            record["status"] = "failed_validation"
        else:
            record["dry_run"] = dry_run(ds, parsed["swrl"])
            record["status"] = "awaiting_approval"
    state = load()
    state["proposals"].append(record)
    state["audit"].append({"at": record["created_at"], "action": "proposed", "proposal": record["id"], "by": record["author"],
                           "status": record["status"]})
    save(state)
    return record


def decide(proposal_id: str, approver: str, decision: str, reason: str) -> dict[str, Any]:
    if decision not in ("approve", "reject") or not approver.strip() or not reason.strip():
        raise ValueError("Approval needs a decision, the approver's name and a reason.")
    state = load()
    record = next((p for p in state["proposals"] if p["id"] == proposal_id), None)
    if record is None:
        raise LookupError("Unknown proposal")
    if record["status"] != "awaiting_approval":
        raise ValueError(f"Proposal is {record['status']}; only validated proposals can be decided.")
    if decision == "approve":
        number = 1 + sum(1 for p in state["proposals"] if p.get("rule_id"))
        record["rule_id"] = f"NL{number:02d}"
        record["status"] = "approved"
    else:
        record["status"] = "rejected"
    record["decision"] = {"by": approver.strip(), "at": _now(), "decision": decision, "reason": reason.strip()}
    state["audit"].append({"at": record["decision"]["at"], "action": decision, "proposal": proposal_id, "by": approver.strip(),
                           "reason": reason.strip()})
    save(state)
    return record


# ---------------------------------------------------------------- effective registry
def effective_rules(ds: Dataset) -> dict[str, Any]:
    """Registry plus human-approved natural-language rules, which run in the SWRL stage."""
    registry = copy.deepcopy(ds.rules)
    approved = [p for p in load()["proposals"] if p["status"] == "approved"]
    for p in approved:
        registry["rules"].append({"id": p["rule_id"], "version": "1.0", "statement": p["statement"], "engine": "swrl",
                                  "rule_type": "swrl_inference", "category": p["category"], "subcategory": "authored from natural language",
                                  "swrl": p["swrl"], "classification": "inference", "severity": "info", "applies_to": ["Platform"],
                                  "status": "approved", "provenance": f"NL by {p['author']}, drafted by {p['llm']['model'] or p['llm']['provider']}, "
                                                                      f"approved by {p['decision']['by']} on {p['decision']['at'][:10]}"})
        swrl_stage = next(s for s in registry["stages"] if s["id"] == "S6")
        swrl_stage["rules"].append(p["rule_id"])
    return registry


def effective_dataset(ds: Dataset) -> Dataset:
    return Dataset(ds.raw, effective_rules(ds), ds.class_closure)
