"""Generic, offline XSD profiler: element paths, types and cardinalities from a local schema set.

Works for any schema family (JEP30, IPC-2581, ...). Schemas stay where the licensee keeps them; the
module stores only the derived path inventory and its source checksums, never the schema text.
Remote imports (xmldsig, MathML, IEC 62474, IP-XACT) are reported as unresolved, not fetched.
XSD 1.1 assertions are not evaluated; this is structural profiling, not schema validation.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from lxml import etree

XS = "{http://www.w3.org/2001/XMLSchema}"


class SchemaSet:
    def __init__(self, directory: Path | str):
        self.directory = Path(directory)
        self.elements: dict[tuple[str, str], etree._Element] = {}
        self.types: dict[tuple[str, str], etree._Element] = {}
        self.groups: dict[tuple[str, str], etree._Element] = {}
        self.prefixes: dict[str, dict[str, str]] = {}
        self.files: dict[str, dict[str, Any]] = {}
        self.unresolved_imports: set[str] = set()
        for path in sorted(self.directory.glob("*.xsd")):
            self._load(path)

    def _load(self, path: Path) -> None:
        raw = path.read_bytes()
        root = etree.fromstring(raw, parser=etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True))
        tns = root.get("targetNamespace", "")
        self.files[path.name] = {"target_namespace": tns, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}
        self.prefixes[path.name] = {k or "": v for k, v in root.nsmap.items()}
        for imp in root.findall(XS + "import") + root.findall(XS + "include"):
            location = imp.get("schemaLocation", "")
            if location and not (self.directory / Path(location).name).is_file():
                self.unresolved_imports.add(imp.get("namespace") or location)
        for node in root:
            name = node.get("name")
            if not name:
                continue
            node.set("{urn:coem}file", path.name)
            if node.tag == XS + "element":
                self.elements[(tns, name)] = node
            elif node.tag in (XS + "complexType", XS + "simpleType"):
                self.types[(tns, name)] = node
            elif node.tag == XS + "group":
                self.groups[(tns, name)] = node

    def _qname(self, node: etree._Element, value: str) -> tuple[str, str]:
        prefix, _, local = value.rpartition(":")
        nsmap = self.prefixes.get(node.get("{urn:coem}file") or self._file_of(node), {})
        return nsmap.get(prefix, ""), local

    def _file_of(self, node: etree._Element) -> str:
        while node is not None:
            if node.get("{urn:coem}file"):
                return node.get("{urn:coem}file")
            node = node.getparent()
        return ""

    def profile(self, root_namespace: str, root_element: str, *, max_depth: int = 6) -> list[dict[str, Any]]:
        """Depth-first element inventory from the root element. Recursion is cut at max_depth or a repeated type."""
        start = self.elements.get((root_namespace, root_element))
        if start is None:
            raise ValueError(f"Root element {{{root_namespace}}}{root_element} not found in {self.directory}")
        rows: list[dict[str, Any]] = []
        self._walk(start, "", 0, max_depth, frozenset(), rows, "1", "1")
        return rows

    def _walk(self, element, parent_path, depth, max_depth, type_stack, rows, min_occurs, max_occurs):
        ref = element.get("ref")
        if ref:
            target = self.elements.get(self._qname(element, ref))
            if target is None:
                rows.append({"path": f"{parent_path}/{ref}", "type": "unresolved-ref", "min": min_occurs, "max": max_occurs, "depth": depth})
                return
            element = target
        name = element.get("name")
        path = f"{parent_path}/{name}"
        type_name = element.get("type")
        type_node = element.find(XS + "complexType")
        if type_name:
            type_node = self.types.get(self._qname(element, type_name))
        rows.append({"path": path, "type": type_name or ("inline" if type_node is not None else "xs:anyType"),
                     "min": min_occurs, "max": max_occurs, "depth": depth,
                     "namespace": self.files.get(self._file_of(element), {}).get("target_namespace", "")})
        if type_node is None or type_node.tag != XS + "complexType" or depth >= max_depth:
            return
        key = id(type_node)
        if key in type_stack:
            rows[-1]["recursive"] = True
            return
        for child, mn, mx in self._children(type_node):
            self._walk(child, path, depth + 1, max_depth, type_stack | {key}, rows, mn, mx)

    def _children(self, node, in_choice: bool = False):
        for child in node:
            tag = child.tag
            if tag == XS + "element":
                # A branch of an xs:choice is not required on its own.
                yield child, ("0" if in_choice else child.get("minOccurs", "1")), child.get("maxOccurs", "1")
            elif tag == XS + "choice":
                yield from self._children(child, True)
            elif tag in (XS + "sequence", XS + "all", XS + "complexContent", XS + "simpleContent"):
                yield from self._children(child, in_choice)
            elif tag in (XS + "extension", XS + "restriction"):
                base = child.get("base")
                if base:
                    base_node = self.types.get(self._qname(child, base))
                    if base_node is not None and base_node.tag == XS + "complexType":
                        yield from self._children(base_node)
                yield from self._children(child)
            elif tag == XS + "group" and child.get("ref"):
                group = self.groups.get(self._qname(child, child.get("ref")))
                if group is not None:
                    yield from self._children(group)

    def manifest(self) -> dict[str, Any]:
        return {"directory": str(self.directory), "files": self.files, "unresolved_imports": sorted(self.unresolved_imports),
                "counts": {"global_elements": len(self.elements), "types": len(self.types), "groups": len(self.groups)}}
