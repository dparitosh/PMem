"""Deterministic configuration checking and search.

Constraints are declared in the dataset with a small set of generic types:
  attribute_equal  all selected definitions in the listed domains share one attribute value
  capacity         sum(consumes[resource]*qty) <= sum(provides[resource]*qty); redundancy "n+1"
                   counts one unit fewer of each redundant provider
  requires         selecting if_option requires one of requires_any
  excludes         at most one of the listed options
  market_scope     options listing markets are only valid for those markets
Domain cardinalities (min/max) are always enforced. Unknown constraint types fail closed.
Search is depth-first over domains with pruning, in dataset order, so results are reproducible.
"""
from __future__ import annotations

from itertools import combinations
from typing import Any, Iterable

from .model import Dataset


def version_key(value: str) -> tuple:
    """Order dotted numeric versions (2.3.1) and letter revisions (A, B) consistently."""
    parts = []
    for piece in str(value).replace("-", ".").split("."):
        parts.append((0, int(piece), "") if piece.isdigit() else (1, 0, piece.upper()))
    return tuple(parts)


def _selected_by_domain(options: dict[str, dict], selection: Iterable[str]) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for option_id in selection:
        result.setdefault(options[option_id]["domain"], []).append(option_id)
    return result


def check(ds: Dataset, platform_id: str, selection: list[str], market: str, *, partial: bool = False) -> list[dict[str, Any]]:
    """Return violations. Empty list means every constraint holds (for partial, holds so far)."""
    platform = ds.platform(platform_id)
    options = ds.options(platform_id)
    violations: list[dict[str, Any]] = []
    unknown = [o for o in selection if o not in options]
    if unknown:
        return [{"constraint": "selection", "rule": None, "message": f"Options not defined on {platform_id}: {unknown}"}]
    by_domain = _selected_by_domain(options, selection)

    for domain in platform["domains"]:
        count = len(by_domain.get(domain["id"], []))
        if count > domain["max"] or (not partial and count < domain["min"]):
            violations.append({"constraint": f"cardinality:{domain['id']}", "rule": None,
                               "message": f"{domain['label']}: {count} selected, allowed {domain['min']}..{domain['max']}",
                               "options": by_domain.get(domain["id"], [])})

    for constraint in platform.get("constraints", []):
        kind = constraint["type"]
        base = {"constraint": constraint["id"], "rule": constraint.get("rule"), "explanation": constraint.get("explanation")}
        if kind == "attribute_equal":
            values = {}
            for domain_id in constraint["domains"]:
                for option_id in by_domain.get(domain_id, []):
                    value = ds.definition_attr(options[option_id]["definition"], constraint["attribute"])
                    if value is not None:
                        values[option_id] = value
            if len(set(values.values())) > 1:
                violations.append({**base, "message": f"{constraint['attribute']} differs: {values}", "options": sorted(values)})
        elif kind == "capacity":
            resource = constraint["resource"]
            demand = supply = 0
            for option_id in selection:
                option = options[option_id]
                attrs = ds.definitions[option["definition"]].get("attributes") or {}
                qty = option["quantity"]
                demand += (attrs.get("consumes") or {}).get(resource, 0) * qty
                provided = (attrs.get("provides") or {}).get(resource, 0)
                if provided:
                    units = qty - 1 if constraint.get("redundancy") == "n+1" and option.get("redundant") and qty > 1 else qty
                    supply += provided * units
            if supply == 0 and partial:
                continue  # provider not chosen yet
            if demand > supply:
                violations.append({**base, "message": f"{resource}: demand {demand} exceeds supply {supply}",
                                   "observed": {"demand": demand, "supply": supply}})
        elif kind == "requires":
            if constraint["if_option"] in selection and not any(o in selection for o in constraint["requires_any"]):
                pending = partial and not all(options[o]["domain"] in by_domain for o in constraint["requires_any"])
                if not pending:
                    violations.append({**base, "message": f"{constraint['if_option']} requires one of {constraint['requires_any']}",
                                       "options": [constraint["if_option"]]})
        elif kind == "excludes":
            chosen = [o for o in constraint["options"] if o in selection]
            if len(chosen) > 1:
                violations.append({**base, "message": f"mutually exclusive: {chosen}", "options": chosen})
        elif kind == "market_scope":
            for option_id in selection:
                allowed = options[option_id].get("markets")
                if allowed and market not in allowed:
                    violations.append({**base, "message": f"{option_id} is not available for {market}", "options": [option_id]})
        elif kind == "version_range":
            # Parametric HW/FW/SW compatibility: definitions in source domains declare version requirements on
            # classes of definitions selected in target domains (class match follows the ontology hierarchy).
            for src_domain in constraint["source_domains"]:
                for src in by_domain.get(src_domain, []):
                    src_def = options[src]["definition"]
                    for req in ds.definition_attr(src_def, constraint.get("requirement_attribute", "version_requirements")) or []:
                        targets = [o for d in constraint["target_domains"] for o in by_domain.get(d, [])
                                   if ds.is_a(ds.definitions[options[o]["definition"]]["class"], req["class"])]
                        if not targets:
                            if not partial and req.get("required", True):
                                violations.append({**base, "message": f"{src_def} requires a {req['class']} but none is selected",
                                                   "parameter": {"class": req["class"], "min": req.get("min"), "max": req.get("max"), "observed": None},
                                                   "options": [src]})
                            continue
                        for tgt in targets:
                            tgt_def = ds.definitions[options[tgt]["definition"]]
                            observed = tgt_def["revision"]
                            low, high = req.get("min"), req.get("max")
                            if (low and version_key(observed) < version_key(low)) or (high and version_key(observed) > version_key(high)):
                                bounds = f"{'>= ' + low if low else ''}{' and ' if low and high else ''}{'<= ' + high if high else ''}"
                                violations.append({**base, "message": f"{src_def} requires {req['class']} {bounds}; {tgt_def['id']} is {observed}",
                                                   "parameter": {"class": req["class"], "min": low, "max": high, "observed": observed},
                                                   "options": [src, tgt]})
        elif kind == "numeric_compare":
            def side(spec):
                if "value" in spec:
                    return spec["value"], True
                chosen = [o for d in spec["domains"] for o in by_domain.get(d, [])]
                if not chosen:
                    return None, False
                path = spec["attribute"].split(".")
                total = 0.0
                for o in chosen:
                    value = ds.definitions[options[o]["definition"]].get("attributes") or {}
                    for step in path:
                        value = (value or {}).get(step) if isinstance(value, dict) else None
                    if value is None:
                        return None, False
                    total += float(value) * (options[o]["quantity"] if spec.get("per_quantity", True) else 1)
                return total, True
            left, lok = side(constraint["left"])
            right, rok = side(constraint["right"])
            if not (lok and rok):
                if not partial and constraint.get("required", True):
                    violations.append({**base, "message": f"{constraint['id']}: parameter not available (UNKNOWN is not compliant)",
                                       "parameter": {"left": left, "right": right}})
                continue
            factor = float(constraint.get("factor", 1))
            target = right * factor
            op = constraint["op"]
            ok = {">=": left >= target, "<=": left <= target, ">": left > target, "<": left < target, "==": left == target}[op]
            if not ok:
                unit = constraint.get("unit", "")
                violations.append({**base, "message": f"{constraint['left'].get('label', 'left')} {left:g} {unit} must be {op} "
                                   f"{factor:g} x {constraint['right'].get('label', 'right')} {right:g} {unit} = {target:g} {unit}",
                                   "parameter": {"left": left, "op": op, "factor": factor, "right": right, "required": target, "unit": unit}})
        else:
            violations.append({**base, "message": f"Unsupported constraint type '{kind}' (fail closed)"})
    return violations


def _domain_choices(domain: dict) -> list[tuple[str, ...]]:
    ids = [o["id"] for o in domain["options"]]
    choices: list[tuple[str, ...]] = []
    for size in range(domain["min"], domain["max"] + 1):
        choices.extend(combinations(ids, size))
    return choices


def search(ds: Dataset, platform_id: str, market: str, *, fixed: dict[str, list[str]] | None = None,
           limit: int = 50, objective: str | None = None) -> dict[str, Any]:
    """Enumerate feasible configurations (bounded). `fixed` pins domains to given options.
    `objective` optionally names a consumes-resource to minimize, applied only after feasibility."""
    platform = ds.platform(platform_id)
    fixed = fixed or {}
    domains = platform["domains"]
    found: list[list[str]] = []
    explored = 0

    def recurse(index: int, chosen: list[str]) -> None:
        nonlocal explored
        if len(found) >= limit:
            return
        if index == len(domains):
            if not check(ds, platform_id, chosen, market):
                found.append(list(chosen))
            return
        domain = domains[index]
        choices = [tuple(fixed[domain["id"]])] if domain["id"] in fixed else _domain_choices(domain)
        for choice in choices:
            explored += 1
            candidate = chosen + list(choice)
            if not check(ds, platform_id, candidate, market, partial=True):
                recurse(index + 1, candidate)

    recurse(0, [])
    if objective:
        options = ds.options(platform_id)

        def cost(sel: list[str]) -> float:
            return sum((ds.definitions[options[o]["definition"]].get("attributes") or {}).get("consumes", {}).get(objective, 0)
                       * options[o]["quantity"] for o in sel)
        found.sort(key=lambda sel: (cost(sel), sel))
    return {"platform": platform_id, "market": market, "feasible": found, "count": len(found),
            "truncated": len(found) >= limit, "nodes_explored": explored}


def explain(ds: Dataset, platform_id: str, selection: list[str], market: str) -> dict[str, Any]:
    """Explain a full selection: feasible, or the conflicting constraints and their rule ids."""
    violations = check(ds, platform_id, selection, market)
    return {"feasible": not violations, "violations": violations}
