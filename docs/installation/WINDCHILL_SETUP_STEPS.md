# Windchill and EIF: setup steps (plain language)

This guide explains, step by step, who sets up what so that EIF can read changes from Windchill and send back an approved result.

Read the status line first. Several parts of this integration are still planned and are not yet in the EIF software.

## Status: what works today

| Part | Works today? | Notes |
| --- | --- | --- |
| EIF endpoints that receive a change and start a decision | Yes | Described in [the PLM event and decision API reference](../api/PLM_EVENT_DECISION_API.md) |
| The Windchill MCP server (on the Windchill computer) | Not in EIF | Built by the customer or the Windchill team |
| The Azure API gateway (APIM) rule for Windchill | Not in EIF | Set up by the customer's Azure team |
| Windchill settings in EIF (`WINDCHILL_MCP_*`) | Not yet | Planned; not in `config/deployment.env.example` yet |
| The EIF poller that asks Windchill for changes | Not yet | Planned |
| The streamable-HTTP connection from EIF to Windchill | Not yet | Planned |

So you can prepare the Windchill side and the Azure side now. You cannot run the whole flow end to end until the EIF parts are built.

## Words used in this guide

- **Windchill**: the product where engineers create and approve changes.
- **MCP server**: a small program on the Windchill computer that answers EIF's questions, such as "what changed?".
- **APIM**: Azure's gateway. Every call from EIF to Windchill goes through it, so it can check the caller, limit traffic and block other computers.
- **Service account**: a Windchill user that EIF uses for read-only work.
- **Subscription key**: a secret that identifies EIF to APIM.
- **Poller**: the part of EIF that asks Windchill every few minutes whether anything changed.

## Step 1. Windchill administrator

1. Create a service account in Windchill. Give it read access to change requests, change notices, parts, BOMs, documents and approvals.
2. Give it write access only to the one field that will store the EIF result. It must not be able to change parts or change state.
3. Confirm that Windchill REST services are on. Open this address in a browser while logged in as the service account. A list of change requests should appear:
   `https://<windchill-host>/Windchill/servlet/odata/ChangeMgmt/ChangeRequests`
4. Install the MCP server on the Windchill computer. It must offer the tools `list_changes`, `get_change`, `get_affected_objects`, `get_bom`, `get_documents`, `get_content_link`, `get_approval` and `record_outcome`.
5. Add one field on the change notice to hold the EIF result, for example `EIF_OUTCOME_ID` and `EIF_OUTCOME_DIGEST`.
5a. Add a marker field `EIF_KIND` on change requests and change notices. Set it to `CAPA` for a corrective and preventive action. Leave it empty for other changes. EIF reads it to tell a CAPA from a plain change.
6. Keep approval inside the normal Windchill workflow. The change board approves there, as today.
7. Agree with EIF which change types and product contexts EIF may read.
8. Create two or three sample changes in a test copy of Windchill. EIF uses them for testing.

Windchill does not need any EIF address or token. Windchill never calls EIF.

## Step 2. Azure team (API gateway)

1. In APIM, publish the Windchill MCP server under the path `/wc-mcp`.
2. Add a rule that accepts only tokens issued for `api://windchill-mcp`.
3. Allow only EIF's computers to call it. Other computers should get "403 Forbidden".
4. Register an app in Microsoft Entra ID for `api://windchill-mcp`. Allow EIF's app to request tokens on behalf of the signed-in person.
5. Create an APIM subscription key for EIF. Give it to the EIF administrator through a secure channel, not by plain email.

## Step 3. EIF administrator

Do these after the EIF features are installed.

1. Store the two secrets in EIF: open **Admin → Service credentials** and add:
   - the APIM subscription key, and
   - the client secret of the Entra app.
   Do not put them in `.env.local`.
2. Add the settings to the environment file. The names are planned and must be confirmed against the release:

   ```text
   WINDCHILL_MCP_ENABLED=true
   WINDCHILL_MCP_URL=https://azdtapimanager.azure-api.net/wc-mcp/mcp
   WINDCHILL_MCP_AUDIENCE=api://windchill-mcp
   WINDCHILL_MCP_POLL_SECONDS=120
   WINDCHILL_MCP_CHANGE_TYPES=ProblemReport,ChangeRequest,ChangeNotice
   ```

   To switch the integration off, set `WINDCHILL_MCP_ENABLED=false`. Nothing else needs to change.
3. Create the PLM source for Windchill changes with `POST /api/v1/pipeline/speed/sources`, then approve it with `POST /api/v1/pipeline/speed/sources/{source_id}/approve`. The source must be approved and enabled, and must belong to the account that records events. Check the request fields in `backend/data_pipeline_service/speed_router.py` before you send them.

## Step 4. Check each link in order

Do not skip ahead. If a check fails, fix it before the next one.

| # | Check | Who | Expected result |
| --- | --- | --- | --- |
| 1 | A computer that is not on the EIF list calls the Windchill address | Azure team | Refused (403) |
| 2 | EIF calls `list_changes` with the test account | EIF admin | A list of changes comes back |
| 3 | EIF calls `get_change` on one of those changes | EIF admin | Number, state and links come back |
| 4 | EIF records one change through `POST /api/v1/pipeline/speed/plm/sources/{source_id}/events` | EIF admin | Answer `202` with a tracking ID |
| 5 | EIF starts the decision for that tracking ID | EIF admin | Answer `202` with a run ID |
| 6 | A person approves the result in Windchill, then EIF calls `record_outcome` | Windchill admin and EIF admin | Receipt returned; the field on the change shows the receipt |
| 7 | Send the same outcome twice | EIF admin | Still only one receipt |

## If something goes wrong

| What you see | Likely cause | What to do |
| --- | --- | --- |
| `403` from APIM | EIF's computer is not on the allowed list | Azure team adds it |
| `401` from APIM or Windchill | Wrong or expired token or key | Check the Entra app and the APIM key |
| `404` from EIF on the event step | Source not approved, not enabled, or owned by another account | Approve the source as the owning account |
| `409` from EIF on the event step | The same event ID was sent with different content | Use a new event ID for the new change |
| Write refused: the change iteration no longer matches | The change was modified after EIF read it (Windchill is meant to check this) | EIF reads the change again, then writes again |

## What is still missing before the first real test

- The EIF poller and the streamable-HTTP connection to Windchill are not built.
- The `WINDCHILL_MCP_*` settings are not in the release yet.
- The Windchill tool names and inputs are proposed. The real MCP server may use other names.

Ask the EIF development team for the release that includes these parts before starting step 3.
