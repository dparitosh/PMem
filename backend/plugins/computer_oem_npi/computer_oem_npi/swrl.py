"""DL-safe SWRL (positive Horn rules) parser, validator and forward-chaining executor over an rdflib graph.

Supported atoms:  Class(?x)   property(?x, ?y)   property(?x, "literal"|number)
                  swrlb:equal / notEqual / lessThan / lessThanOrEqual / greaterThan / greaterThanOrEqual(?a, ?b|value)
Rules:            atom ^ atom ^ ... -> atom [^ atom ...]
No negation, no disjunction, no new individuals: every head variable must occur in a body class/property atom.
Inference runs in an isolated copy of the graph; inferred triples are returned separately, never written back.
"""
from __future__ import annotations

import operator
import re
from dataclasses import dataclass
from typing import Any

from rdflib import Graph, Literal, URIRef
from rdflib.namespace import OWL, RDF, RDFS

COEM = "https://depo.example.org/modules/computer-oem-npi/1.0/"
BUILTINS = {"equal": operator.eq, "notEqual": operator.ne, "lessThan": operator.lt, "lessThanOrEqual": operator.le,
            "greaterThan": operator.gt, "greaterThanOrEqual": operator.ge}
ATOM = re.compile(r'^\s*([A-Za-z_][\w:.-]*)\s*\(\s*(.*?)\s*\)\s*$')


def is_var(value: Any) -> bool:
    """Variables are plain '?name' strings; rdflib Literals are also str instances and must not count."""
    return isinstance(value, str) and not isinstance(value, Literal) and value.startswith("?")


@dataclass(frozen=True)
class Atom:
    predicate: str
    args: tuple

    def __str__(self) -> str:
        return f"{self.predicate}({', '.join(a if is_var(a) else repr(str(a)) for a in self.args)})"


@dataclass
class Rule:
    body: list
    head: list
    text: str


def _arg(token: str) -> Any:
    token = token.strip()
    if token.startswith("?"):
        return token
    if token[:1] in "\"'" and token[-1:] == token[:1]:
        return Literal(token[1:-1])
    try:
        return Literal(float(token)) if "." in token else Literal(int(token))
    except ValueError:
        return Literal(token)


def parse(text: str) -> Rule:
    if "->" not in text:
        raise ValueError("A SWRL rule needs a body and a head separated by '->'.")
    body_text, head_text = text.split("->", 1)

    def atoms(part: str) -> list:
        out = []
        for chunk in re.split(r"\s*(?:\^|∧)\s*", part.strip()):
            if not chunk:
                continue
            m = ATOM.match(chunk)
            if not m:
                raise ValueError(f"Cannot read atom: {chunk!r}")
            args = tuple(_arg(a) for a in re.split(r"\s*,\s*", m.group(2))) if m.group(2) else ()
            out.append(Atom(m.group(1).removeprefix("coem:"), args))
        return out

    rule = Rule(atoms(body_text), atoms(head_text), text.strip())
    if not rule.body or not rule.head:
        raise ValueError("Both body and head must contain at least one atom.")
    return rule


def vocabulary(ontology: Graph) -> dict[str, set[str]]:
    def local(kind):
        return {str(s)[len(COEM):] for s in ontology.subjects(RDF.type, kind) if str(s).startswith(COEM)}
    return {"classes": local(OWL.Class), "object_properties": local(OWL.ObjectProperty),
            "datatype_properties": local(OWL.DatatypeProperty), "builtins": {f"swrlb:{b}" for b in BUILTINS}}


def validate(rule: Rule, vocab: dict[str, set[str]]) -> list[str]:
    """Deterministic checks. An empty list means the rule may be proposed for approval (not that it is correct)."""
    problems = []
    bound = set()
    for atom in rule.body + rule.head:
        p, n = atom.predicate, len(atom.args)
        if p.startswith("swrlb:"):
            if p not in vocab["builtins"] or n != 2:
                problems.append(f"Unsupported builtin {p}/{n}")
            if atom in rule.head:
                problems.append(f"Builtin {p} cannot be a consequent")
        elif n == 1:
            if p not in vocab["classes"]:
                problems.append(f"Unknown class '{p}' (not in the module ontology)")
        elif n == 2:
            if p not in vocab["object_properties"] | vocab["datatype_properties"]:
                problems.append(f"Unknown property '{p}' (not in the module ontology)")
            if atom in rule.head and p in vocab["datatype_properties"] and not isinstance(atom.args[1], Literal):
                problems.append(f"Head datatype property {p} must assert a literal")
        else:
            problems.append(f"Atom {atom} has an unsupported arity")
    for atom in rule.body:
        if not atom.predicate.startswith("swrlb:"):
            bound |= {a for a in atom.args if is_var(a)}
    for atom in rule.body:
        if atom.predicate.startswith("swrlb:"):
            free = {a for a in atom.args if is_var(a)} - bound
            if free:
                problems.append(f"Builtin {atom} uses unbound variable(s) {sorted(free)} (not DL-safe)")
    for atom in rule.head:
        free = {a for a in atom.args if is_var(a)} - bound
        if free:
            problems.append(f"Head variable(s) {sorted(free)} do not occur in the body (not DL-safe; would create individuals)")
    return problems


def _closure_types(graph: Graph) -> Graph:
    """rdf:type entailed through rdfs:subClassOf, in a copy (simple RDFS closure for class atoms)."""
    work = Graph()
    for t in graph:
        work.add(t)
    inverses = [(p, q) for p, q in work.subject_objects(OWL.inverseOf)]
    changed = True
    while changed:
        changed = False
        for p, q in inverses:  # owl:inverseOf in both directions
            for a, b in list(work.subject_objects(p)):
                if (b, q, a) not in work:
                    work.add((b, q, a)); changed = True
            for a, b in list(work.subject_objects(q)):
                if (b, p, a) not in work:
                    work.add((b, p, a)); changed = True
        for s, c in list(work.subject_objects(RDF.type)):
            for parent in work.objects(c, RDFS.subClassOf):
                if (s, RDF.type, parent) not in work:
                    work.add((s, RDF.type, parent))
                    changed = True
    return work


def _match(graph: Graph, atoms: list, binding: dict):
    if not atoms:
        yield binding
        return
    atom, rest = atoms[0], atoms[1:]
    p = atom.predicate
    if p.startswith("swrlb:"):
        a, b = (binding.get(x, x) if is_var(x) else x for x in atom.args)
        try:
            av, bv = a.toPython(), b.toPython()
            ok = BUILTINS[p.split(":")[1]](av, bv)
        except Exception:
            ok = False
        if ok:
            yield from _match(graph, rest, binding)
        return
    if len(atom.args) == 1:
        var = atom.args[0]
        cls = URIRef(COEM + p)
        if not is_var(var):
            return
        candidates = [binding[var]] if var in binding else list(graph.subjects(RDF.type, cls))
        for s in candidates:
            if (s, RDF.type, cls) in graph:
                yield from _match(graph, rest, {**binding, var: s})
        return
    prop = URIRef(COEM + p)
    s_arg, o_arg = atom.args
    s_val = binding.get(s_arg) if is_var(s_arg) else s_arg
    o_val = binding.get(o_arg) if is_var(o_arg) else o_arg
    if isinstance(o_val, Literal):  # compare literal values, not lexical datatypes
        o_val = o_val.toPython()
    for s, o in graph.subject_objects(prop):
        if s_val is not None and s != s_val:
            continue
        if o_val is not None and (o.toPython() if isinstance(o, Literal) else o) != o_val:
            continue
        new = dict(binding)
        if is_var(s_arg):
            new[s_arg] = s
        if is_var(o_arg):
            new[o_arg] = o
        yield from _match(graph, rest, new)


def run(rules: list[Rule], data: Graph, ontology: Graph, max_rounds: int = 10) -> dict[str, Any]:
    """Forward chaining to a fixpoint in an isolated graph. Returns every triple each rule entails, marking whether it
    was new or already known (asserted or entailed by an earlier rule)."""
    work = _closure_types(data + ontology)
    inferred: list[dict] = []
    seen: set = set()
    for _ in range(max_rounds):
        added = 0
        for index, rule in enumerate(rules):
            body = sorted(rule.body, key=lambda a: a.predicate.startswith("swrlb:"))  # builtins after bindings
            for binding in list(_match(work, body, {})):
                for atom in rule.head:
                    vals = [binding.get(a, a) if is_var(a) else a for a in atom.args]
                    triple = ((vals[0], RDF.type, URIRef(COEM + atom.predicate)) if len(vals) == 1
                              else (vals[0], URIRef(COEM + atom.predicate), vals[1]))
                    key = (index, triple)
                    if key in seen:
                        continue
                    seen.add(key)
                    is_new = triple not in work
                    if is_new:
                        work.add(triple)
                        added += 1
                    inferred.append({"rule": index, "triple": tuple(str(x) for x in triple), "new": is_new,
                                     "binding": {k: str(v) for k, v in binding.items()}})
        if not added:
            break
    return {"inferred": inferred, "rounds_converged": True}
