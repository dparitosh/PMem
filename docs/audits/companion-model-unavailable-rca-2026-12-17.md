# Root cause: chat says "The configured language model is unavailable"

Date: 2026-12-17. Machine: local EIF install, branch EIF. Evidence: `logs/windows-services/agentic.err.log`
and its archive, direct calls to the model gateway with the app's own settings, and the code history.

## Short answer

There are two separate causes. Neither one is a change in EIF code or in `.env.local`.

| # | When | What happens | Where it fails | Cause |
|---|------|--------------|----------------|-------|
| 1 | Since at least 12 Dec | The model replies (HTTP 200); the app discards the reply | `validate_summary` in `backend/agentic_service/prompt_security.py` | llama3 does not follow the strict citation format (every paragraph must end with `[evidence:ID]`) |
| 2 | Since 16 Dec 23:38 | Every model call returns HTTP 500 after about 21 s | Azure API Management `azdtapimanager.azure-api.net/ollama` → the Ollama server behind it | The Ollama server behind the gateway does not answer |

In both cases the chat shows the retrieved records and the same message: "The configured language
model is unavailable". That message hides cause 1, which is a rejected reply, not an unavailable model.

## Cause 1: replies rejected by the citation check

- Every Knowledge Companion model reply in the logs was rejected as `invalid_response` (ValueError):
  - 12 Dec: 68 rejections.
  - 13 Dec: 12 rejections.
  - 16 Dec: 9 rejections.
  - No Companion answer is logged as accepted.
- The model calls that did succeed on 11–15 Dec (HTTP 200) came from other features, such as agents,
  change intelligence and ontology review. Those features have their own output checks. This is why
  "the model was working earlier" is true for them, but not for the chat.
- The 9 rejections on 16 Dec were the demo questions asked again during the recordings: prompt size
  2690 tokens, seven times. They were not new failures.
- The code check is unchanged since 11–12 Dec:
  - The prompt asks for at most 150 words.
  - Every paragraph and list item must end with an `[evidence:ID]` citation.
  - llama3 (8B) often writes an intro sentence, or a list item without a citation, and one such
    line rejects the whole reply.
- The log records only the error type, not which rule failed, so the exact rule cannot be proven
  from the logs.
- Fix applied: `COMPANION_CITATION_MODE=lenient` (commit e75eeaa), set in this machine's `.env.local`.
  Unverified: the gateway has been down since this setting went in.

## Cause 2: gateway returns 500

Direct tests on 17 Dec, using the app's endpoint, model `llama3:latest` and its `api-key` header:

| Request | Result |
|---------|--------|
| "Say OK", no streaming | 500 after 22 s |
| "Say OK", streaming | 500 after 22 s |
| "Say OK" with `num_ctx` 8192 | 500 after 22 s |
| Large prompt | 500 after 22 s |
| Same call without a key | 401 at once (the key is valid; the gateway checks it) |
| `/api/tags`, `/api/version` | 404 (the gateway publishes only `/api/chat`) |

- Even the smallest request fails, and always after the same ~21 s. That points to the gateway's
  backend, the Ollama host, being down or unreachable from Azure. It does not point to request size,
  settings or the key.
- The gateway's `activityId` values (for example `ec55d948-527b-4089-8415-d2b65cc77789`) let the
  gateway owner find these calls in the Azure API Management traces.

### Confirmed root cause of the 500 errors: cold model, gateway timeout

Retest on 17 Dec around 00:25, with nothing changed on the gateway:

| Request | Result |
|---------|--------|
| First call, `llama3:latest` | 200 "OK!" after 74.6 s |
| Next calls | 200 in under 1 s |
| Unknown model | 404 "model not found" at once (the backend is reachable) |

- After a period without use, the Ollama server unloads the model from memory. The next request
  has to load it again, which takes over a minute.
- Azure API Management gives up on the backend after about 20 s and returns 500.
- The calls that failed were therefore waiting for the model to load. They do not show a broken
  gateway configuration. Once one call waited long enough, the model stayed loaded and every call
  worked.
- Prevention, for the gateway owner:
  - Keep the model loaded on the Ollama server (`OLLAMA_KEEP_ALIVE=-1` or a long duration there).
  - Or raise the APIM backend timeout above the model's load time.
  - EIF can also ask for keep-alive on each request with `OLLAMA_KEEP_ALIVE` (default 30m; see
    `config/settings-catalog.txt`). That covers only the gap between EIF's own requests.

## What did not change

- Chat model code: no commits between 12 Dec and e75eeaa.
- `.env.local`: the only change is the added `COMPANION_CITATION_MODE=lenient`. The settings
  `USE_LLM=ollama`, `COMPANION_LLM_ENABLED=true` and `OLLAMA_STREAMING_ENABLED=true` are unchanged.

## Actions

1. Gateway owner: check the Ollama backend behind `azdtapimanager.azure-api.net/ollama`. Is it
   running, is the model loaded, and does the backend URL in APIM still point at it? Use the
   activity ids above.
2. Once the gateway answers, ask one chat question and confirm that the "Model interpretation" text
   appears in lenient mode.
3. Done (17 Dec): a rejected reply now has status `citation_check_failed`.
   - The log line names the failed rule (`rule=paragraph_citation` and similar), never the reply text.
   - The chat now says the model replied but its answer did not cite the evidence as required,
     instead of "unavailable".
   - The generation action names the rule and suggests a stronger model or `COMPANION_CITATION_MODE=lenient`.
