# Release readiness: SysML import, KPI assistant and Memory insights (2026-12-13)

| Item | Value |
| --- | --- |
| Commit | `3a492af` (EIF). This audit record was added afterwards and is not in the ZIP |
| ZIP | `EIF-customer-release-3a492af.zip`, 23,980,063 bytes, 1,353 files; copy and `.sha256` in `deliverables\customer-release\` (git-ignored) |
| SHA-256 | `fd44ae5a003d09b9cd829b70ba36a85476985239a869fb99e6f84fdc2ef9211a` |
| Build | `build_customer_release.py` from a clean worktree with the verified reasoner jar: PASS |
| Replaces | `0fcd75e` |

## What changed

- **SysML import:** an XMI file can be loaded as a SysML model through Change Control.
- **KPI Decision Assistant:** answers, daily history and charts from approved reporting data.
- **Memory insights:** opens on what the agents learned from quality records instead of a raw question list. Repeated questions are
  one entry. Unnamed model elements show their type instead of a tool identifier.
- **Installer:** also provides the workflows for SysML checks and KPI reporting (INSTALLATION.md section 3.2). The release check requires the new modules.

## Defects found and fixed

| Defect | Evidence | Fix |
| --- | --- | --- |
| After an upgrade a browser could keep showing the old screens | The live check loaded the previous bundle; the page had no `Cache-Control` | Pages are rechecked on each load (`no-cache`), with a test |
| Memory insights showed no findings, only repeated questions and internal terms | Live check of all tabs | New page and `GET /api/v1/memory/insights` |
| Two importer tests failed in the full run | `NameError: _stats` in the test's copied scope; the importer itself defines it | Test scope completed |

## Tests

| Suite | Result |
| --- | --- |
| Backend, full (main checkout) | 4,272 passed, 38 skipped |
| Frontend, full (main checkout) | 1,345 passed |
| Live | SugarPlant SysML model: 491 records and 497 links in file, job and graph. KPI questions: 16 of 17 correct. Memory insights: five tabs, part and cause filters, search, saved-question link, dark mode |
| ZIP content | New modules and jar present; no .env, keys, logs, poller state or node_modules |

## Not verified or open

- Not installed on a clean machine. Windchill was unavailable, so no new Windchill checks were run.
- The KPI question "What types of jobs ran?" returns only the total.
- Reporting tables are refreshed by a person, not automatically.
- No cause is confirmed and no lesson is approved yet, so the reuse section is empty. Several analysed records are Windchill test entries.
- Record connections ranks model structure; in SugarPlant the top results are unnamed technical elements.
- 29 backend files (7,601 lines) are not reached by a service, worker or script. Static evidence only; some are hand-run tools. Review separately before deleting.

## Superseding build 36fbbaf (2026-12-13)

| Item | Value |
| --- | --- |
| ZIP | `EIF-customer-release-36fbbaf.zip`, 23913718 bytes, 1332 files |
| SHA-256 | `592765c7d10246a4c4ca2add66b5f325e512610c7c463233697cada3bbb4974a` |
| Change since 3a492af | Memory insights tables; [unused code removal](unused-code-removal-2026-12-13.md) |
| Tests | Backend 4,214 passed; frontend 1,345 tests pass (two suites rerun after the last change) |

Use this ZIP instead of 3a492af. It has not been installed on a clean machine.
