# Change journey: functional audit (2026-12-10)

Reviewer view: functional consultant (quality / change management). Walk-through of the live EIF frontend
(http://127.0.0.1:3000) for the Windchill change journey: issue → change request → impact assessment and
recommendation → review and approval → change order → outcome back to Windchill. No code was changed for this audit.

## Journey as a user meets it today

| Step | Where the user has to go | What they see |
|---|---|---|
| 1 Issue arrives | Quality Management → Issues | 19 rows for 9 Windchill changes, raw object ids, no title or state |
| 2 Change request | Change Control → Change requests | 27 requests, every Windchill one titled "Process retained events" |
| 3 Impact and recommendation | Recommendations → Engineering investigation | Only the demo change CHG-INV-031; Windchill changes absent |
| 4 Root cause / solutions | Recommendations → Root cause analysis | CAPA / NC records, not linked to the change being approved |
| 5 Review and approve | Change Control → change detail | Approval matrix, "Accept request (does not execute)", data-flow terms |
| 6 Change order / outcome | Change Control → Change orders; Windchill | CO numbers only; the outcome PDF lands in Windchill |

The user must know five screens and translate between three numbering schemes (Windchill 00009, EIF CR-2026-000021,
CO-2026-0000xx) with no link between them on screen.

## Findings

| # | Finding | Impact | Severity |
|---|---|---|---|
| F1 | No single change record: the Windchill change, the EIF CR, the CO, the impact assessment, the CAPA/RCA and the approval live on different screens with no cross-links | User gets lost; approvers decide without the evidence in front of them | High |
| F2 | Windchill change requests appear in Change Control as "Process retained events"; the Windchill number, title, state and affected parts are not shown | Approver cannot tell which engineering change they are approving | High |
| F3 | Approval screen speaks platform language ("retained event selection", "Data Flow", "workflow version", "plan digest", "credential-bound review") instead of business terms (impact, risk, affected parts, decision) | Business approvers cannot judge what they sign; risk of rubber-stamping | High |
| F4 | The impact assessment and recommendation are only visible after approval ("Engineering decision: available after approved event processing is verified") | The approval happens before the decision basis is visible: the order is inverted for a change board | High |
| F5 | Engineering investigation lists only the demo scenario (CHG-INV-031); real Windchill changes cannot be analysed there | Impact screen unusable for live changes | High |
| F6 | Change Control mixes quality changes with platform/data changes (workflow definitions, RDF deduplication, ontology publications) in one register | Quality users see noise; platform users see quality work | Medium |
| F7 | Quality Management issues list repeats a change once per event (00009 ×3, CR-IM-0001 ×3), shows object ids instead of names, and offers "Prepare change request" for changes already prepared | Duplicates and wrong next action | Medium |
| F8 | Approval matrix shows "No named assignee", "version 0", and requester may approve own request | No clear owner; weak segregation of duties for a quality process | Medium |
| F9 | Forms are free-text only ("Business reason or review note"); no structured fields for decision, disposition, effectivity, risk, conditions | Inconsistent records; nothing to report on | Medium |
| F10 | CAPA / NC (RCA, solutions) are not linked to the change requests they lead to, though EIF already knows the shared parts | Corrective action and change are judged separately | Medium |
| F11 | Status vocabulary differs per screen (submitted / Awaiting processing / executed / Authorization retained / needs_recovery) and per system (Windchill EIF_STATUS) | No common understanding of "where is my change" | Medium |
| F12 | Page header "Connected to 10 services" and Back/Forward buttons on every page; no breadcrumb into the record | Low orientation value | Low |

## Recommended target journey

One **Change workspace** per Windchill change, opened from a single **Changes inbox**:

1. **Inbox** (replaces the Issues list and the CR register for quality users): one row per Windchill change —
   number, title, Windchill state, EIF stage (one vocabulary: New → Assessed → In review → Approved → Ordered →
   Closed), owner, due date, next action. Filters: my actions, stage, plant/product. Platform changes move to
   their own register.
2. **Change workspace** with a stage tracker at the top and five tabs in process order:
   - *Summary* — Windchill change (number, title, state, reason), affected parts, linked CAPA/NC, EIF CR/CO numbers.
   - *Impact* — impact assessment: where-used, configurations, requirements and risks; the recommendation and options.
   - *Root cause* — linked CAPA/NC investigation (RCA and selected solution), escape point.
   - *Review & approval* — structured form (below); decisions history; segregation-of-duties check.
   - *Outcome* — change order, attachments and attributes written back to Windchill, EIF_STATUS.
3. **Structured forms**:
   - *Change request review*: decision (approve / approve with conditions / return / reject), disposition,
     effectivity (date, serial/lot), risk rating, conditions, rationale (required), reviewer.
   - *Change order authorization*: implementation plan, effectivity confirmation, verification method, release
     approver; requester cannot authorize (configurable).
4. Show the impact and recommendation **before** the approval decision (fixes F4).

## Proposed delivery order

1. Inbox + change workspace shell with stage tracker and Summary tab (F1, F2, F7, F11).
2. Impact tab fed from live Windchill changes (F5) and Root cause tab linked by shared parts (F10).
3. Structured review and authorization forms in business language, matrix with named roles (F3, F8, F9).
4. Separate platform change register (F6); header clean-up (F12).

The approval rules, the Windchill write-back and the evidence gates stay as they are; this is a presentation and
flow change on top of the existing services.

## Progress (2026-12-10)

| Step | Status | Findings addressed |
|---|---|---|
| 1 Changes inbox + change workspace (`#/changes`), Windchill number as the only identifier | Done (d6bd817) | F1, F2, F7, F11 |
| 2 Impact (live where-used) and Root cause (CAPA / NC / PR on the same parts) tabs | Done (c1bdec9) | F4, F5, F10 |
| 3 Structured review: change request review (decision, risk, effectivity, conditions, rationale) and change order authorization (plan, verification, rationale), in business language | Done | F3, F9 |
| 4 Change Control register: Windchill number and title for Windchill changes (links to the workspace); scope filter All / Engineering changes (Windchill) / Platform changes | Done | F6, identifier |
| Open | Named approvers and requester/approver separation (F8): supported by Approval matrix settings, needs the approver names from the business; header clean-up (F12) | — |
