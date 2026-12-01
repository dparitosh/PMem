# Deploy folder restructure — 30 November 2026

## Change

- `infra/`, `tools/`, `scripts/`, `standalone/`, `integrations/` and the root launch scripts (`Setup-DEPO.cmd`, `install-`, `configure-`, `update-`, `manage-`, `diagnose-depo.ps1`, `certify-depo-release.ps1`) moved to `deploy/`.
- `plugins/` moved to `backend/plugins/`.
- Unused root packages `mapping/` and `parsers/` were removed, together with the three tests that covered only them. `ontology/` stays at the root because the backend loads its TTL files.
- About 250 files were updated: root-climbing paths in the moved scripts gained one level, repository-relative paths gained `deploy/`, and `from tools…` imports became `from deploy.tools…`. Root launch scripts resolve the release root as the parent of `deploy/`. The moves are staged in git, not committed.

Start command: `.\deploy\manage-depo.ps1 -Action Start` from the PMem folder.

## Verification

- `.\deploy\manage-depo.ps1 -Action Start` completed. The configuration, schema, credentials, all 10 services and 3 workers, endpoint validation, baseline jobs and frontend checks passed. Ports 8110–8119 and 3100 respond.
- `.\deploy\diagnose-depo.ps1 -Phase Package` passed release package integrity.
- Installation and deployment tests (481): the same 11 failures as before the move, measured against a pre-move snapshot.
- Full backend suite: 3658 passed, 117 failed, 5 errors. The full suite had no pre-move baseline. The failing tests were re-run and searched for missing-path and import errors, and none involve the moved folders. One test, which still asserted the old `.\infra\…` guide text, was fixed.
- Frontend (`NODE_OPTIONS=--no-experimental-webstorage`): 1225 of 1267 pass. The 42 failures are the same as before.

## Findings

- **R1 — upgrades of existing installs.** `deploy/infra/deployment/retired-files.json` lists files to remove during an upgrade. It does not list the old root locations (`infra/`, `tools/`, root `install-depo.ps1`, …). An in-place upgrade of an older install would therefore leave a duplicate old copy beside `deploy/`. Add the old root paths to the retired list before shipping an upgrade.
- **R2 — dangling references that predate the move.** Docs and retired lists still mention files that never existed in the repository, such as `scripts/requirements_3dx.txt`, `start-zeppelin.ps1` and `generate_engineering_demo.py`. Clean these up separately.
- **R3 — existing failures.** `INSTALLATION.md` is 306 lines and its test allows at most 300. The service catalog lists the original app's ports instead of 8110–8119. Both failed before this change.
