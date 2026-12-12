# Customer release 3ba4fc7 — 2026-12-11

**Package:** `release-dist/EIF-customer-release-3ba4fc7.zip` (not in git), 23,876,500 bytes,
SHA-256 `991d808d3f179cc3de1b43cc3142e01b8fecafa06aa61b51da33c8665ce21855`, 1,326 tracked files.
**Revision:** `3ba4fc7` on branch `EIF`, built from a clean detached worktree (no uncommitted files; the main checkout's
uncommitted edits to `local_llm.py`, `goal_routes.py` and their tests from another session are not included — the packaged
copies were compared byte for byte with the commit). The verified OWL-DL worker jar (git-ignored build output) was added;
the packager checks it against `reasoner/manifest.json`.

**Command:** `backend\.dt_venv\Scripts\python.exe deploy\tools\build_customer_release.py --output release-dist\EIF-customer-release-3ba4fc7.zip`
→ `PASS: 1326 tracked release files; runtime data and development evidence excluded.`

## Tests (local, mocked services unless stated)

| Suite | Command | Result |
|---|---|---|
| Backend, full, clean worktree at 3ba4fc7 | `python -m pytest -q -p no:cacheprovider -o addopts="" backend/tests` | 4,101 passed, 41 skipped, 1 failed |
| Frontend | `npx --no-install vitest run` (main checkout, e53d378 + same frontend) | 1,315 passed |

The one failure, `test_parse_xmi_backend.py::test_parse_xmi`, needs the AP239 XMI sample under `data/domain_models`, which
is local data not in git; it passes in the main checkout. An earlier full run at e53d378 found a real defect (Companion
rejected the Changes page, HTTP 422), fixed in 3ba4fc7.

Live checks on this workstation (Windchill test server via the Windchill MCP server, Ollama via the APIM gateway):
CR 10015 (no affected objects → reported failed, EIF_STATUS=FAILED), CR 10016 (Open → nothing; AI Pending → EIF CR-2026-000030,
outcome attached; attribute write refused by Windchill's review lock), CR 10017 (AI Pending → EIF CR-2026-000032, attached,
EIF_STATUS=COMPLETED_IMPACT, then Under Review). RCA on NC-IM-0001 and CAPA-IM-0002 accepted.

## Package content checks

Installer stops tracked services before Setup and restarts after it; launcher sets PYTHONUTF8=1; CR impact rule AI_PENDING;
discovery submits only AI_PENDING changes; submit failures reported (no endless retry); RCA skips EIF's own `EIF-` source
values; Companion accepts the Changes page; Ollama context fitting. No `.env*`, virtual environment, logs, poller state,
outbox, keys or `node_modules` in the ZIP.

## Not run / open

- No install of this ZIP on a clean customer-like machine; the installer change (stop before Setup) is verified by review
  and the deployment tests only.
- Windchill review lock: the review must start after EIF_STATUS is COMPLETED_IMPACT (Windchill team).
- Change Control approvals ran as automated approvals in this environment; confirm the customer's approval mode.
- Offline tokenizer (tiktoken `cl100k_base`) for graph embeddings is not bundled; first use needs the cached file.

## Superseding build 0b801f2 — 2026-12-12

Documentation-only change after 3ba4fc7 (`INSTALLATION.md`: where the ZIP comes from, how to build it, Install-EIF.cmd, size).
`EIF-customer-release-0b801f2.zip`, 23,878,155 bytes, SHA-256
`3a5418f0fc7ce1bb84e64a278010712d28f09b1d49a37b3fef30f235522bf21d`, 1,326 files, built from a clean worktree at 0b801f2 with
the same verified OWL-DL worker. Copy kept with its `.sha256` in `deliverables\customer-release\` (git-ignored). Code is
identical to 3ba4fc7, so the test results above apply; installation-document tests: 48 passed.

## Superseding build 0fcd75e (2026-12-12)

| Item | Value |
| --- | --- |
| Commit | `0fcd75e` (EIF; also the GitHub default branch from 2026-12-12) |
| ZIP | `EIF-customer-release-0fcd75e.zip`, 23,879,849 bytes, 1,326 files |
| SHA-256 | `731fa38e4cc27ceb43bcb5df3da03a395f67896efd239c6efeec612b124ff4fc` |
| Build | `build_customer_release.py` from a clean worktree with the verified reasoner jar: PASS |
| Change since 0b801f2 | Start/Restart name missing Windchill settings instead of the poller exiting silently; CONFIGURATION.md "Windchill: turn it on" block |
| Tests | deployment 43 passed; installation/documentation/configuration 134 passed, 1 skipped; `test-startup-control.ps1` PASS |
| Content checks | startup check, settings block and jar present; no .env, keys, logs, poller state or node_modules |

Use this ZIP instead of 0b801f2.
