"""Load and index a module dataset. Nothing here knows about specific products."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MODULE_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATASET = MODULE_ROOT / "synthetic" / "portfolio.json"
DEFAULT_RULES = MODULE_ROOT / "rules" / "rule-registry.json"

# Class hierarchy comes from the module ontology; kept here as a parsed lookup.
ONTOLOGY_FILE = MODULE_ROOT / "ontology" / "computer-oem-npi-v1.ttl"


def _load_class_parents() -> dict[str, set[str]]:
    from rdflib import Graph, RDFS, URIRef
    from rdflib.namespace import OWL, RDF

    ns = "https://depo.example.org/modules/computer-oem-npi/1.0/"
    graph = Graph().parse(ONTOLOGY_FILE, format="turtle")
    direct: dict[str, set[str]] = {}
    for cls in graph.subjects(RDF.type, OWL.Class):
        if isinstance(cls, URIRef) and str(cls).startswith(ns):
            name = str(cls)[len(ns):]
            direct[name] = {str(p)[len(ns):] for p in graph.objects(cls, RDFS.subClassOf)
                            if isinstance(p, URIRef) and str(p).startswith(ns)}
    closure: dict[str, set[str]] = {}

    def ancestors(name: str, seen: frozenset = frozenset()) -> set[str]:
        if name in closure:
            return closure[name]
        result = {name}
        for parent in direct.get(name, ()):
            if parent not in seen:
                result |= ancestors(parent, seen | {name})
        closure[name] = result
        return result

    for name in direct:
        ancestors(name)
    return closure


@dataclass
class Dataset:
    raw: dict[str, Any]
    rules: dict[str, Any]
    class_closure: dict[str, set[str]] = field(default_factory=_load_class_parents)

    @classmethod
    def load(cls, dataset: Path | str = DEFAULT_DATASET, rules: Path | str = DEFAULT_RULES) -> "Dataset":
        return cls(json.loads(Path(dataset).read_text(encoding="utf-8")),
                   json.loads(Path(rules).read_text(encoding="utf-8")))

    def with_updates(self, path: Path | str) -> "Dataset":
        """Return a new dataset with an evidence update appended. Existing records are never overwritten."""
        update = json.loads(Path(path).read_text(encoding="utf-8"))
        raw = json.loads(json.dumps(self.raw))
        for key, records in update.get("append", {}).items():
            raw.setdefault(key, []).extend(records)
        return Dataset(raw, self.rules, self.class_closure)

    # ---- lookups ----
    @property
    def definitions(self) -> dict[str, dict]:
        return {d["id"]: d for d in self.raw["definitions"]}

    @property
    def platforms(self) -> dict[str, dict]:
        return {p["id"]: p for p in self.raw["platforms"]}

    @property
    def rule_index(self) -> dict[str, dict]:
        return {r["id"]: r for r in self.rules["rules"]}

    def platform(self, platform_id: str) -> dict:
        try:
            return self.platforms[platform_id]
        except KeyError:
            raise ValueError(f"Unknown platform: {platform_id}") from None

    def options(self, platform_id: str) -> dict[str, dict]:
        """Option id -> option with its domain id attached."""
        result = {}
        for domain in self.platform(platform_id)["domains"]:
            for option in domain["options"]:
                result[option["id"]] = {**option, "domain": domain["id"]}
        return result

    def class_parents(self, class_name: str) -> list[str]:
        """Direct superclasses (module namespace) from the ontology."""
        from rdflib import Graph, RDFS, URIRef
        if not hasattr(self, "_parents"):
            ns = "https://depo.example.org/modules/computer-oem-npi/1.0/"
            g = Graph().parse(ONTOLOGY_FILE, format="turtle")
            self._parents = {}
            for s, o in g.subject_objects(RDFS.subClassOf):
                if isinstance(s, URIRef) and isinstance(o, URIRef) and str(s).startswith(ns) and str(o).startswith(ns):
                    self._parents.setdefault(str(s)[len(ns):], []).append(str(o)[len(ns):])
        return sorted(self._parents.get(class_name, []))

    def is_a(self, class_name: str, ancestor: str) -> bool:
        return ancestor in self.class_closure.get(class_name, {class_name})

    def definition_attr(self, definition_id: str, attribute: str) -> Any:
        return dict(self.definitions[definition_id].get("attributes") or {}).get(attribute)
