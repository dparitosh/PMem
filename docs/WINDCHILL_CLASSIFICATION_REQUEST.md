# Request to the Windchill MCP team: publish classification

**From:** EIF integration
**Date:** 2026-12-10
**Server:** Windchill MCP through APIM (`/wc-mcp/mcp`), Windchill REST Services OData v7

## What we need

EIF needs to read Windchill objects by their classification: the classification tree, and the parts (and documents, if classified) under each class, with their classification attribute values. Reads only. EIF writes nothing.

## What we found (live, read only, 2026-12-10)

| Check | Result |
|---|---|
| `wc_describe_domain` with `domain: ClfStructure` | `Unknown domain ClfStructure` |
| `wc_describe_domain` with `Classification`, `ClfMgmt` | `Unknown domain` |
| Domains that answer | `ProdMgmt`, `DocMgmt`, `ChangeMgmt`, `CAPA`, `PTC` |
| Part `SHAFT-1500` (Design) properties | No classification binding attribute; only the custom `PART_CATEGORY` (empty) |
| `wc_query` on `ProdMgmt/Parts` with `expand: Classifications` | HTTP 400: property not defined on type `Part` |
| `ProdMgmt` Part navigation properties | Uses, UsedBy, DescribedBy, References, Alternates, Substitutes, ... no classification |

## Please publish

1. **The `ClfStructure` domain** through `wc_describe_domain` and `wc_query`:
   - `ClfNodes`: the classification tree (node internal name, display name, parent node, path).
   - Each node's attributes (name, data type, unit), so EIF can map them.
2. **The part's classification**, in `ProdMgmt`:
   - The classification binding attribute on `Part` (the node a part is classified in), and its classification attribute values.
   - The same on `Document`, if documents are classified.
3. **A filter by class**, for example `wc_query` on `ProdMgmt/Parts` with a filter on the binding attribute (or on `ClfNodes` with an expand to the classified objects), with paging (`top`/`skip` or next links). EIF reads in batches.

## Needed in Windchill (by the Windchill admin)

- The classification binding attribute is added to the part type (and document type, if used).
- Parts are classified, so the binding attribute has a value.

## Technical details for the MCP team

Names below follow PTC Windchill REST Services (WRS). Confirm the exact names against your release's `$metadata` (`/Windchill/servlet/odata/v7/ClfStructure/$metadata` and `.../ProdMgmt/$metadata`). If a name differs, tell us the real one; EIF maps whatever is published.

### A. Windchill (Windchill admin)

| # | Step | Where | Check |
|---|---|---|---|
| A1 | Classification structure exists (classification nodes and their attributes) | Classification Administration | Nodes visible in Classification Administrator |
| A2 | Add the **classification binding attribute** to the part type (`wt.part.WTPart`, or the soft type used) and, if needed, to the document type | Type and Attribute Management, constraint "Classification Binding" | Attribute appears on the part's Classification section |
| A3 | Classify the parts (for the test: `SHAFT-1500`, `BRG-6206-CN`, `ASM-ROT-1500`, `IM-1500`) | Part > Edit > Classification | Part page shows the class and its values |
| A4 | Give the MCP service account read access to classification nodes and to classified parts in every product and library context | Policy Administration / context team | Account sees the parts and their classification in the UI |

### B. Windchill REST Services

| # | Step | Detail |
|---|---|---|
| B1 | **ClfStructure domain** enabled and reachable | `GET /Windchill/servlet/odata/v7/ClfStructure/$metadata` returns 200 for the MCP account. It ships with WRS; if 404, the installed WRS version or domain configuration lacks it |
| B2 | Classification on the part entity | After A2, `GET .../ProdMgmt/Parts?$filter=Number eq 'SHAFT-1500'` returns the binding attribute as a complex property (in WRS usually type `PTC.ClfStructure.ClassificationInfo`: `ClfNodeInternalName`, `ClfNodeDisplayName`, `ClfNodeHierarchyDisplayName`, and `ClassificationAttributes` with `InternalName`, `DisplayName`, `Value`) |
| B3 | Filter parts by class | `$filter` on the binding attribute's node name, e.g. `<BindingAttr>/ClfNodeInternalName eq '<node>'`. If WRS does not support that filter in your release, say which call lists the objects classified under a node |
| B4 | Paging | `$top`/`$skip` honoured, or `@odata.nextLink` returned for large results |

### C. MCP server

The server answers `Unknown domain` for domains outside its list, so it keeps an allow list or a metadata cache.

| # | Step | Detail |
|---|---|---|
| C1 | Add `ClfStructure` to the allowed domains | Read only (GET). No write or action tools for this domain |
| C2 | Reload the `$metadata` cache for `ProdMgmt` (and `DocMgmt`) after A2 | So `wc_describe_domain ProdMgmt` lists the binding attribute on `Part` |
| C3 | `wc_describe_domain ClfStructure` | Returns entity sets (e.g. `ClfNodes`), types, properties and navigation (parent, children, attributes) |
| C4 | `wc_query` on `ClfStructure` | Supports `filter`, `select`, `expand`, `orderby`, `top`, and passes paging through (`skip` argument, or the next link in the result) |
| C5 | `wc_query` on `ProdMgmt/Parts` | Accepts a filter on the classification binding attribute (B3) and `select` of it |
| C6 | APIM | No change: same `/wc-mcp/mcp` endpoint and `api-key` header |

### D. Acceptance tests (EIF runs these, read only)

| # | MCP call | Expected |
|---|---|---|
| D1 | `wc_describe_domain` `{"domain": "ClfStructure"}` | Not an error; lists the node entity set |
| D2 | `wc_query` `{"domain": "ClfStructure", "entity_set": "ClfNodes", "top": 50}` | Classification nodes with internal and display names, parent |
| D3 | `wc_query` `{"domain": "ProdMgmt", "entity_set": "Parts", "filter": "Number eq 'SHAFT-1500' and View eq 'Design'"}` | Row includes the binding attribute with node name and attribute values |
| D4 | `wc_query` on `ProdMgmt/Parts` filtered by one node (B3), `top: 25` | Only parts classified under that node; paging works past 25 |
| D5 | Same calls as a user without access to a context | Parts from that context are not returned (security trimming holds) |

## Questions

1. Which Windchill REST Services version is installed, and is the `ClfStructure` domain enabled there?
2. What is the internal name of the classification binding attribute on the part type?
3. Can the MCP tools page through more than one batch (next link, or `skip`)?
4. Which account does the MCP server use, and can it read all classified parts, in every context?

## What EIF does with it

1. It reads the tree and then the objects under each class, in batches.
2. It maps them to CEIM: the class node, the part or document, and an "is classified as" link, plus the classification attribute values.
3. Each load is an event that needs approval in Change Control before it reaches the graph, like the change and BOM loads today.
