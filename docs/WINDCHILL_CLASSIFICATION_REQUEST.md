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

## Questions

1. Which Windchill REST Services version is installed, and is the `ClfStructure` domain enabled there?
2. What is the internal name of the classification binding attribute on the part type?
3. Can the MCP tools page through more than one batch (next link, or `skip`)?
4. Which account does the MCP server use, and can it read all classified parts, in every context?

## What EIF does with it

1. It reads the tree and then the objects under each class, in batches.
2. It maps them to CEIM: the class node, the part or document, and an "is classified as" link, plus the classification attribute values.
3. Each load is an event that needs approval in Change Control before it reaches the graph, like the change and BOM loads today.
