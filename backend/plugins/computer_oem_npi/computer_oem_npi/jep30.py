"""JEP30 PartModel adapter driven by adapters/jep30-mapping.json.

Steps: profile the licensee's local schema set -> structurally check an instance against the profile ->
extract mapped records -> resolve identities only through explicit crosswalk identifiers -> report every
instance element the mapping did not consume (loss report). Nothing is inferred from names.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from lxml import etree

from .model import MODULE_ROOT, Dataset
from .xsd_profile import SchemaSet

MAPPING_FILE = MODULE_ROOT / "adapters" / "jep30-mapping.json"


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _path(element: etree._Element, root: etree._Element) -> str:
    parts = []
    while element is not None:
        parts.append(_local(element.tag))
        if element is root:
            break
        element = element.getparent()
    return "/" + "/".join(reversed(parts))


def _find(node: etree._Element, rel: str) -> list[etree._Element]:
    current = [node]
    for step in rel.split("/"):
        current = [c for n in current for c in n if isinstance(c.tag, str) and _local(c.tag) == step]
    return current


def _text(node: etree._Element, rel: str) -> tuple[str | None, list[etree._Element]]:
    hits = _find(node, rel)
    return ((hits[0].text or "").strip() or None if hits else None), hits


def schema_dir(explicit: str | Path | None = None) -> Path:
    mapping = json.loads(MAPPING_FILE.read_text(encoding="utf-8"))
    value = explicit or os.environ.get(mapping["source"]["schema_location_setting"])
    if not value:
        raise RuntimeError(f"Set {mapping['source']['schema_location_setting']} to the local JEP30 schema folder (not bundled).")
    return Path(value)


def ingest(instance: Path | str, ds: Dataset, *, schemas: str | Path | None = None) -> dict[str, Any]:
    mapping = json.loads(MAPPING_FILE.read_text(encoding="utf-8"))
    src = mapping["source"]
    schema_set = SchemaSet(schema_dir(schemas))
    profile = schema_set.profile(src["root_namespace"], src["root_element"], max_depth=8)
    known_paths = {row["path"] for row in profile}
    raw = Path(instance).read_bytes()
    root = etree.fromstring(raw, parser=etree.XMLParser(resolve_entities=False, no_network=True))
    if root.tag != f"{{{src['root_namespace']}}}{src['root_element']}":
        raise ValueError(f"Instance root is {root.tag}, expected {{{src['root_namespace']}}}{src['root_element']}")

    # Structural check against the schema profile (XSD 1.1 validation is not available offline here).
    unknown_paths = sorted({_path(e, root) for e in root.iter() if isinstance(e.tag, str)} - known_paths)

    tree = root.getroottree()
    key = tree.getpath
    consumed: set[str] = set()
    records: dict[str, list[dict]] = {}
    for kind, spec in mapping["records"].items():
        for node in _find(root, spec["path"]):
            consumed.add(key(node))
            record: dict[str, Any] = {"_path": _path(node, root)}
            for field, rel in spec.get("fields", {}).items():
                value, hits = _text(node, rel)
                consumed.update(key(h) for h in hits)
                for h in hits:  # parents of a nested field path are consumed too
                    p = h.getparent()
                    while p is not None and p is not node:
                        consumed.add(key(p))
                        p = p.getparent()
                record[field] = value
            for field, rel in spec.get("parent_fields", {}).items():
                value, hits = _text(node.getparent(), rel)
                consumed.update(key(h) for h in hits)
                record[field] = value
            for flag, rel in spec.get("flags", {}).items():
                hits = _find(node, rel)
                consumed.update(key(h) for h in hits)
                record[flag] = bool(hits)
            records.setdefault(kind, []).append(record)
    # Container elements on the way to mapped records are structure, not data loss.
    for node in list(root.iter()):
        if key(node) in consumed:
            p = node.getparent()
            while p is not None:
                consumed.add(key(p))
                p = p.getparent()
    unmapped = sorted({_path(e, root) for e in root.iter()
                       if isinstance(e.tag, str) and key(e) not in consumed and (e.text or "").strip()})

    module = _to_module(ds, mapping, records)
    return {
        "adapter": {"id": mapping["id"], "version": mapping["version"]},
        "schema": {"edition": src["schema_edition"], **schema_set.manifest(), "profiled_paths": len(profile)},
        "instance": {"file": Path(instance).name, "sha256": hashlib.sha256(raw).hexdigest()},
        "structural_check": {"unknown_paths": unknown_paths, "conforms_to_profile": not unknown_paths,
                             "note": "Paths checked against the schema profile; XSD 1.1 assertions and remote imports not validated."},
        "records": records, "loss_report": {"unmapped_values": unmapped}, "module_records": module,
    }


def _resolve(ds: Dataset, scheme: str, value: str | None, collection: str) -> str | None:
    if not value:
        return None
    for item in ds.raw.get(collection, []):
        for ident in item.get("identifiers", []):
            if ident.get("scheme") == scheme and ident.get("value") == value:
                return item["id"]
    return None


def _to_module(ds: Dataset, mapping: dict, records: dict[str, list[dict]]) -> dict[str, Any]:
    rules = mapping["to_module"]
    parts = {p["id"]: p for p in records.get("orderable_part", [])}
    out: dict[str, Any] = {"notices": [], "alternative_assertions": [], "unresolved": []}
    for kind in ("discontinuance", "change_notice"):
        for notice in records.get(kind, []):
            if notice.get("rescinded"):
                continue
            affected_part = parts.get(notice.get("affected_parts_document") or "")
            part_number = affected_part.get("part_number") if affected_part else None
            definition = _resolve(ds, rules["identity_scheme"], part_number, "definitions")
            manufacturer = _resolve(ds, "jep30:ManufacturerID", affected_part.get("manufacturer_id") if affected_part else None, "suppliers")
            if not definition:
                out["unresolved"].append({"record": notice["id"], "reason": f"No explicit crosswalk for part number {part_number!r}"})
                continue
            out["notices"].append({
                "id": notice.get("tracking_number") or notice["id"], "kind": rules["notice_kind"][kind], "supplier": manufacturer,
                "definition": definition, "revision": affected_part.get("version"),
                "effective_from": notice.get(rules["notice_effective_from"]), "last_time_buy": notice.get(rules["notice_last_time_buy"]),
                "status": "active", "summary": notice.get("title") or notice["id"],
                "provenance": {"source": "JEP30", "record": notice["id"], "path": notice["_path"]}})
    for alt in records.get("alternative_part", []):
        definition = _resolve(ds, rules["identity_scheme"], alt.get("part_number"), "definitions")
        supplier = _resolve(ds, "jep30:ManufacturerID", alt.get("manufacturer_id"), "suppliers")
        out["alternative_assertions"].append({
            "part_number": alt.get("part_number"), "definition": definition, "supplier": supplier,
            "status": "source assertion (not an OEM approval)", "provenance": {"source": "JEP30", "record": alt["id"]}})
        if not definition:
            out["unresolved"].append({"record": alt["id"], "reason": f"No explicit crosswalk for part number {alt.get('part_number')!r}"})
    return out
