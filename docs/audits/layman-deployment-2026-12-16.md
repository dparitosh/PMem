# Audit: can a non-specialist install EIF? (2026-12-16)

Scope: the Windows customer installation from a release, as a person without PowerShell, network or database
experience would do it. Read from the code on branch `EIF` (commit `8a9e499`) and from the failures seen at the customer
site (`E:\App\PMem`, services on `10.0.2.16`, Ollama and Windchill behind an Azure gateway). No secret values are quoted.

## Verdict

**Same computer only (browser on the EIF server): workable for a careful non-specialist,** once a database administrator
has done step 1.3. Setup asks few questions, creates all keys and checks its own result.

**Used from other computers (the normal customer case): not workable for a non-specialist today.** Setup never asks
about it, about 8 settings must then be edited by hand and agree with each other, and several EIF scripts still talk to
`127.0.0.1` whatever the settings say. The customer site failed five times in a row for these reasons, not for wrong
values typed by the person.

| Area | Rating | Why |
| --- | --- | --- |
| Prerequisites (Python, Node, Java, psql) | Fair | Clear table with check commands; four separate installers, new window after each |
| Database and graph preparation | Hard | Needs a DBA: SQL script, `pg_hba.conf` edit, reload. Neo4j database creation is not scripted |
| Getting the release | Hard | The ZIP is not on GitHub; building it needs Maven, a JDK and a clean checkout |
| Guided Setup, same computer | Good | 3 questions, keys created, preflight before anything stops |
| Access from other computers | **Poor** | Not asked by Setup; 8 linked settings by hand; scripts ignore them (see F1, F2) |
| Language model behind a gateway | Fair | Setup asks the right things; the check confused "not restarted" with a gateway fault (fixed in `8a9e499`) |
| Windchill | Fair | Good check (`Check-EIF-Agents.cmd`); write switches are easy to turn on by mistake |
| Upgrades | Fair | `.env.local` kept (right), but new settings and comments are not merged unless the person runs `configure-eif.ps1 -UpdateMissing` |
| Error messages | Good | Most name the setting and the fix; a few point at the wrong cause (F1, F2) |
| Documentation | Fair | `INSTALLATION.md` is ordered and under 500 lines, but uses jargon (preflight, APIM, CORS, ODS, scram); the operator reference is 5,693 lines |

## Findings, most harmful first

### F1. Install verification, demo loader and Windchill reader use 127.0.0.1 although the services listen elsewhere

With `EIF_SERVICE_HOST=10.0.2.16` the services listen only on that address, but:

| Place | Effect at the customer |
| --- | --- |
| `deploy/infra/windows/install-oneclick.ps1` lines 274 and 279 | `Install-EIF.cmd` reports every service and the frontend as FAIL after a good installation |
| `deploy/infra/windows/load-eif-demo.ps1` (probe, pipeline fallback, demo config) | `Load-EIF-Demo.cmd` stops with "EIF services not reachable" |
| `backend/windchill_mcp/poller.py` defaults for `EIF_PLM_DATA_BASE`, `EIF_AGENTIC_BASE`, `EIF_OSLC_BASE` | The poller cannot record changes or start agents unless all three are typed by hand |
| `backend/windchill_mcp/setup_source.py` default | Registering the Windchill source fails the same way |
| `deploy/infra/windows/setup-eif.ps1` line 195 | Setup writes `OSLC_BASE_URL=http://127.0.0.1:8015` into every new file, so published links point at the wrong computer |
| `deploy/standalone/engineering_ods/eif_ods.py` | Refuses plain http to anything but 127.0.0.1, so the demo cannot reach EIF's own services on a private address |

The services' own calls to each other are fine: `start-eif-services.ps1` derives the ten `..._SERVICE_URL` values from
`EIF_SERVICE_HOST`. Only the scripts and tools outside the services were left on 127.0.0.1.

**Status: fixed.** One rule everywhere: an EIF address that is missing or empty follows `EIF_SERVICE_HOST` and
`EIF_LOCAL_SERVICE_BASE_PORT` (`backend/eif_platform/service_urls.py`, `Resolve-EifOwnAddresses` in
`runtime-config.ps1`). Covered: install verification, demo loader and demo tool, Windchill reader and source setup, OSLC
link address (Setup no longer writes 127.0.0.1), settings check. Plain http to EIF's own private address no longer needs
`ALLOW_INSECURE_INTERNAL_HTTP`; any other private address still does. A filled-in value always wins.

**Workaround today, settings only:** `EIF_SERVICE_HOST=0.0.0.0` with `EIF_LOCAL_SERVICE_HOST` and `EIF_FRONTEND_HOST`
set to the server address. The services then answer on both addresses. Limit ports 8010 to 8019 in the firewall.

### F2. An empty line is not the same as a missing line

`EIF_AGENTIC_BASE=` (empty) makes the poller use an empty address and refuse to start, while a removed or commented line
uses the default. The template itself ships several settings as `NAME=` with an empty value, and people naturally empty a
line they do not understand. Every address setting should treat empty as "use the default".
**Status: fixed** for every EIF address (see F1). Other settings still need the same review.

### F3. Setup does not ask whether other computers will use EIF

Setup always writes a same-computer file (127.0.0.1, automatic local sign-in). For network use the person must change
`EIF_SERVICE_HOST`, `EIF_LOCAL_SERVICE_HOST`, `EIF_FRONTEND_HOST`, `ALLOWED_ORIGINS`, `OSLC_BASE_URL`,
`EIF_BROWSER_AUTH_MODE`, `EIF_LOCAL_SESSION_AUTHORITY_URL` and, with Windchill, three more addresses plus
`ALLOW_INSECURE_INTERNAL_HTTP`. Getting one wrong gives errors that do not name the cause (for example local sign-in
with a network address, or a missing slash in `http:/10.0.2.16`).
**Recommendation:** one address, derived everywhere (started in the working tree), and Setup reads it instead of a
fixed recipe: "Address other computers use to open EIF [press Enter for this computer only]".

### F4. The running EIF keeps old settings until restart, and nothing said so

Services read `.env.local` only at start. A changed file plus no restart looked like a gateway fault (`route_missing`).
**Status:** fixed in `8a9e499`: `Check-EIF-Agents.cmd` now names the difference and says to restart. The same check
would help in `Check-EIF-Settings.cmd`.

### F5. Dangerous switches are one word away

`WINDCHILL_AUTO_APPROVE`, `WINDCHILL_ESCAPE_WRITE_ENABLED`, `WINDCHILL_ATTRIBUTE_WRITE_ENABLED` and
`WINDCHILL_ATTACH_ENABLED` were all `true` in the customer file. The settings check only adds a note. A non-specialist
copying a colleague's file turns on writes into Windchill without knowing.
**Recommendation:** make the check stop (MUST FIX) unless a second line names who agreed, for example
`WINDCHILL_WRITE_APPROVED_BY=<name>`.

### F6. Upgrades leave `.env.local` in an older layout

Keeping the file is right (keys must survive). But new settings and corrected comments appear only in
`config/deployment.env.example`; the customer file showed hand-edited comments and hand-added settings.
`configure-eif.ps1 -UpdateMissing` exists but is mentioned once, inside a bullet list in step 2.3.
**Recommendation:** run the merge automatically during an upgrade, keeping every value and key, and print what was added.

### F7. Values that look valid but are not

`EIF_TENANT_ID=TCS_IAE_DT` breaks the documented rule (lower case, hyphens). `NEO4J_URI=neo4j://127.0.0.1:7687` on a
server whose databases are elsewhere. Copying from a web page turned `www.w3.org,standards.iso.org` into a Markdown link.
**Recommendation:** the settings check should validate the format of every identifier and address, and warn on `[`, `]`
or `(` in a value.

### F8. Secrets live in one plain text file that people paste into chats and e-mails

All database, graph, gateway and EIF keys are in `.env.local`. The customer file was pasted in full several times.
**Recommendation:** a `Show-EIF-Settings.cmd` that prints the file with every key and password masked, for support use.

### F9. Too many ways in

`Install-EIF.cmd`, `deploy\Setup-EIF.cmd` (menu), `setup-eif.ps1`, `configure-eif.ps1`, `diagnose-eif.ps1`,
`Check-EIF-Settings.cmd`, `Check-EIF-Agents.cmd`, `Load-EIF-Demo.cmd`. For a non-specialist, one menu with numbered
choices (install, check settings, check agents, load demo, restart) is easier than eight entry points.

### F10. Getting the release needs a build machine

The release ZIP is not on GitHub. A customer with only the repository must install Maven and a JDK and build it.
**Recommendation:** attach each release ZIP and its SHA-256 to a GitHub Release.

## Order of work

1. Done: F1 and F2.
2. F3: a Setup question for the address other computers use; everything else derived from it.
3. F5: stop on Windchill write switches without a named approver.
4. F6: automatic settings merge on upgrade.
5. F7, F8, F9, F10.

## How this was checked

- Code read: `INSTALLATION.md`, `deploy/infra/windows/{setup-eif,install-oneclick,load-eif-demo,check-eif-settings,
  runtime-config,start-eif-services}.ps1`, `backend/windchill_mcp/{poller,setup_source,acceptance}.py`,
  `backend/eif_platform/{service_urls,frontend_server}.py`, `config/settings-catalog.txt`.
- Search for fixed `127.0.0.1` in deployment scripts and backend code outside tests.
- Customer evidence: output of `Check-EIF-Agents.cmd` and `Load-EIF-Demo.cmd` from `E:\App\PMem`, and the customer
  `.env.local` (values not reproduced).
- Gateway reachability tested from the build machine and, by the customer, from the EIF server (model answered).
