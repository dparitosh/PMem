# Installation and settings audit, 2026-12-13

Scope: every installation script, the steps in `INSTALLATION.md`, `.env.local` with its template, and the old configuration reference. Question asked: does a person who installs EIF for the first time know what to enter, and why?

Answer before this change: no. The template listed settings without saying who has the value, Setup asked unexplained questions, and 13 guides linked to a configuration reference that is not in the repository.

## Found and corrected

| # | Finding | Effect on the user | Correction |
| --- | --- | --- | --- |
| 1 | The one-click installer created the database schema `semantic`; the settings use `eif` | A first installation stopped at the database stage | The installer creates the schema that the settings name |
| 2 | Setup never asked for the schema | A customer with another schema name could not finish without editing the file | Setup asks, with `eif` as the default |
| 3 | Setup never mentioned the language model | AI answers stayed off without a reason | Optional third question: Ollama, OpenAI, Mistral, Anthropic or later |
| 4 | Setup allowed `127.0.0.1` but not `localhost` | Opening `http://localhost:3000` failed | Both are allowed |
| 5 | No step checked the settings; the installer stopped at the first missing value with its name only | Repeated failed runs | `Check-EIF-Settings.cmd`: all problems at once, what each is for and what to enter |
| 6 | The configuration reference was missing and used former names | No explanation of any setting | `docs/installation/SETTINGS_REFERENCE.md`, 246 settings, part of step 2.3; all links corrected |
| 7 | Template, guide and code were maintained separately | They contradicted each other | One source, `config/settings-catalog.txt`, produces both; a test fails when they differ or a setting is not used |
| 8 | The template contained the gateway address of one test site | New installations pointed to it | Blank default; example addresses in the guides |
| 9 | The Windchill example switched on both write settings | Copying it enabled writes to Windchill | Writes are `false` in the example, with a condition |
| 10 | The one-click check called Ollama although model discovery was off | False warning behind a gateway | The check respects `OLLAMA_DISCOVERY_ENABLED` |
| 11 | Error messages named the wrong installation step; unreadable characters in the pgAdmin steps; `semantic` in older guides | Wrong turn during installation | Corrected |
| 12 | Four installer self-tests failed before this work | Installer faults went unnoticed | Test fixtures repaired |

Three scripts that could only edit the missing reference were removed and listed in `retired-files.json`.

## The installation steps now

1. Step 1.4: collect the values (a table with what, why, who has it, usual value).
2. Step 2.2: Setup asks for exactly those values and explains each.
3. Step 2.3: check the settings.
4. Step 2.6: optional features, one at a time, after EIF runs.

## Evidence

- Installer self-tests, offline: settings check, Setup questions, Setup configuration, Setup preflight, gateway registration, prerequisites, configuration generation, existing-configuration update, API-key production profile, Neo4j preflight.
- Setup questions were answered automatically in an isolated folder for five cases: defaults, own schema with an Ollama gateway, cloud model, encrypted remote servers, and an invalid schema name.
- The settings check and the one-click diagnostics were run read-only on the working installation: complete, no setting to correct.
- `backend/tests/test_settings_guide.py` and the full backend suite.

## Not verified

- A complete installation on a clean computer with new, empty PostgreSQL and Neo4j servers.
- The database creation step of the one-click installer against a real server: `psql` is not installed on the audit computer.
- `.env.local` of the working installation was not changed. `CHANGE_CONTROL_READ_TOKEN` is absent there, which is allowed for an existing installation.

## To add or change a setting

Edit `config/settings-catalog.txt`, run `python deploy/tools/documentation/build_settings_guide.py`, and commit the three files together.

**Follow-up 2026-12-14:** a customer server that listens on its private address passed the settings check although the Windchill reader
could not start. The check now also reports: reader addresses that are refused (http without `ALLOW_INSECURE_INTERNAL_HTTP`) or still point
to 127.0.0.1, automatic browser sign-in on a network address, two different Ollama servers, keys when `AUTH_MODE` is absent, browser
addresses on another host, model keys sent over http, and Windchill settings that act without a person. `EIF_AGENTIC_BASE` is now in the
template, the refusal message says when to keep http, and the advice for `AGENTIC_MODEL_CONTEXT_TOKENS` is corrected.
