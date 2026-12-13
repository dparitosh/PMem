# Engineering investigation list: real sources (2026-12-13)

**Problem:** the list on Recommendations, Decision alternatives had two entries, read from two JSON files shipped with the code.
Windchill changes, quality records and the published graph were not used.

**Now:** nothing is built in. The list joins three sources, each read from where EIF keeps it.

| Group | Source | Entries here |
| --- | --- | --- |
| Windchill changes | The decision EIF recorded and attached to the change (JSON and PDF), from the poller state and outbox | 17 |
| Windchill quality records | Retained cause analyses and corrective options (PostgreSQL) | 14 |
| Investigations with tested options | Published ontologies in the knowledge graph with `impacts` and `considersAlternative` links | 2 |

- The first two groups open the stored result: no model call, and they work while Windchill is offline.
- Graph cases use the role names of the approved mapping profile. Each published ontology is analysed on its own; the latest
  publication of a change wins. A new publication appears within 30 seconds.
- "Demo data" is shown when the change record itself names a scenario, synthetic or demo origin.
- An unreadable source is named on the page and the others stay listed. One case returns 503, not "unknown", when the graph is
  down, and the Windchill poller logs that instead of treating it as "no investigation".
- `CI_INVESTIGATION_SCENARIO` is now only an offline replacement for the graph and has no default.

**Upgrade effect:** a site that relied on the shipped demo files sees those cases only after publishing the Engineering ODS ontology.

**Limits:** Windchill options carry no cost, lead time or requirement test result, so they are not ranked. Records EIF has not
analysed are not listed. Test records in Windchill appear like any other record.

## Checks

| Check | Result |
| --- | --- |
| Graph against former files, both cases | Same options, costs, checks, rules and engine choice; only the order differed |
| Live, all 31 Windchill entries opened | No errors |
| Live, both graph cases with the AI agent | Accepted, same option as the recorded decision |
| Frontend, full | 1,347 passed |
| Backend, full | 4,222 passed, 38 skipped |
