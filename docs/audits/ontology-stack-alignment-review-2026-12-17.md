# Ontology stack alignment review (2026-12-17)

Compares the ontology stack presented in `deliverables/Engineering-Intelligence-Fabric-At-a-Glance.pptx`
(slides 1-3) and `deliverables/Engineering-Intelligence-Fabric-Ontologies-and-Business-Purpose.pptx` with what the
running application shows. Read-only review; nothing was changed.

## 1. The stack as presented

| Layer | Contents in the decks |
|---|---|
| Industry foundation | PCA IDO 4.2 (ISO 23726-1 context), DIN EN 61360 2.0.4 property model |
| Application ontology | NEXUS business core: physical part, part design, document, requirement, manufacturing activity |
| Standards & domain models | AP242, AP239, AP243, QIF, Teamcenter PLMXML, SysML/XMI, B2MML/ISA-95, BatchML/ISA-88, JEDEC JEP30 |

Slide 3 places this as the "semantic layer" under ten services, with reviewed mappings and a published engineering graph.

## 2. What the application shows today

`GET /api/v1/ontologies` returns 13 entries as one flat list:

| Entry | Versions listed | Status |
|---|---|---|
| Decision ontology (`ceim_decision`) | 1.0 and 1.1 | approved |
| Engineering ODS, historical decisions (`engineering_memory_ods`) | 2 | approved + in review |
| Engineering ODS, follow-up investigation (`engineering_memory_ods_20261208`) | 2 | approved + in review |
| Engineering ODS, HeartSense enclosure | 2 | approved |
| Windchill to AP242 product alignment | 3 | draft |
| PLMXML to AP242 product alignment | 1 | draft |
| Merged Windchill AP242 alignment | 1 | draft (merged) |

The industry foundation (PCA IDO, DIN EN 61360, NEXUS core) is embedded and served by `/api/v1/ontologies/foundation`,
but the UI shows it only inside the inference workbench (`OntologyFoundationPanel`), not as the base of a stack.

## 3. Gaps

1. **No layers.** The app lists ontologies flat. Nothing says which layer an ontology belongs to or what it builds on.
2. **Foundation is hidden.** The base of the stack is reachable only from the inference workbench.
3. **The decks omit the ontologies the business actually uses.** The Decision ontology and the Engineering ODS
   ontologies drive Decision memory, change decisions and the chat, yet appear in neither deck.
4. **Standards are vocabularies, not registered ontologies.** Of the nine standards, only AP242 appears, and only as
   alignment drafts. AP239, AP243, QIF, SysML, B2MML, BatchML and JEP30 have schema/parser support but no registered
   ontology. The decks state this in footnotes; the slide layout still reads as if they were in place.
5. **Version clutter.** 13 entries describe 7 ontologies; superseded and in-review copies sit beside the current ones.
6. **Alignments are drafts.** All AP242 alignments are draft, so the standards layer has no approved link to the
   application ontology.

## 4. Proposed aligned stack (four layers)

| Layer | Ontologies | Shown in the app as |
|---|---|---|
| 1 Industry foundation | PCA IDO 4.2, DIN EN 61360 | Base of the stack, read-only, with source and checksum |
| 2 Application ontology | NEXUS business core | Builds on layer 1 |
| 3 Standards & domain models | AP242 (alignments), then other standards as each is registered | Registered / not registered yet, honestly marked |
| 4 Business & decision ontologies | Decision ontology, Engineering ODS (historical, follow-up, HeartSense) | Builds on layers 2-3; feeds Decision memory, changes, chat |

Each ontology shows one current version; older and in-review versions move to its history.

## 5. Short video series (live app, no slides)

1. The ontology stack: foundation to business ontologies.
2. Decision ontology in Graph Explorer.
3. Decision memory, short-term and long-term memory.
4. A change end to end: impact, root cause, engineering investigation, decision, assigned reviewer.
5. The chat: answers that match the decision record.
6. Engineering Insights: what-if impact, similar parts, process context.
7. Learning: closed cases to approved lessons (needs Windchill).
