"""Bounded, tool-free language-model calls shared by the change-intelligence modules.

Provider selection: CI_LLM_PROVIDER, then USE_LLM, then ollama. Callers keep their own prompts and gate the output.
"""
from __future__ import annotations

import json
import os
import re


def llm_provider() -> str:
    """CI_LLM_PROVIDER selects the model for change intelligence; defaults to the platform's USE_LLM."""
    return (os.getenv('CI_LLM_PROVIDER') or os.getenv('USE_LLM') or 'ollama').strip().lower()


CHARS_PER_TOKEN = 3  # conservative for JSON evidence; Ollama counted about 4 on real prompts
FACT_TEXT_LIMIT = 600


def _tokens(text: str) -> int:
    return len(text or '') // CHARS_PER_TOKEN + 1


def ollama_keep_alive() -> dict:
    """OLLAMA_KEEP_ALIVE (for example 30m or -1) keeps the offline model loaded between requests, so a request after an
    idle spell does not wait for the model to load again. Unset: Ollama's own default (5 minutes)."""
    value = os.getenv('OLLAMA_KEEP_ALIVE', '').strip()
    return {'keep_alive': value} if value else {}


def ollama_window() -> int:
    """The model's usable context window. Ollama silently stops at the model's own limit whatever num_ctx asks
    (llama3: 8192), and a gateway may not expose /api/show, so it is configured: OLLAMA_NUM_CTX, else
    OLLAMA_NUM_CTX_MAX (default 8192; raise it for long-context models such as llama3.1)."""
    return int(os.getenv('OLLAMA_NUM_CTX', '').strip() or os.getenv('OLLAMA_NUM_CTX_MAX', '').strip() or 8192)


def _evidence_list(value: dict) -> tuple[dict, str] | None:
    """The list of evidence facts in an agent prompt: top level, or inside a correction round's 'context'."""
    for key in ('evidence', 'facts'):
        if isinstance(value.get(key), list):
            return value, key
    inner = value.get('context')
    return _evidence_list(inner) if isinstance(inner, dict) else None


def fit_to_window(system: str, prompt: str, max_tokens: int) -> tuple[str, dict, int]:
    """Fit an Ollama request into the model's window: (prompt, options, evidence facts left out).

    Cloud models read the whole prompt; a local model reads only its window and drops the start (the instructions)
    without an error. The answer keeps up to max_tokens but at most 3/8 of the window; the prompt gets the rest.
    When the prompt is an agent's JSON evidence, long fact texts are shortened and the last facts (the agents list
    the record and its own parts first) are left out until it fits; a cited id therefore always exists."""
    window = ollama_window()
    answer = max(256, min(int(max_tokens), window * 3 // 8))
    options = {'temperature': 0, 'num_predict': answer, 'num_ctx': window}
    budget = (window - answer - 256 - _tokens(system)) * CHARS_PER_TOKEN  # in characters
    if len(prompt or '') <= budget:
        return prompt, options, 0
    try:
        value = json.loads(prompt)
    except ValueError:
        return prompt, options, 0
    found = _evidence_list(value) if isinstance(value, dict) else None
    if not found:
        return prompt, options, 0
    holder, key = found
    facts = [dict(f, text=str(f['text'])[:FACT_TEXT_LIMIT]) if isinstance(f, dict) and len(str(f.get('text', ''))) > FACT_TEXT_LIMIT else f
             for f in holder[key]]
    holder[key] = []
    note = f'{len(facts)} of {len(facts)} evidence items were left out to fit the model; say so in the gaps if they could matter.'
    room = budget - len(json.dumps(value)) - len(note) - 32  # what the facts may use, with room for the note
    kept = 0
    for fact in facts:  # one pass: each fact costs its JSON plus a separator
        room -= len(json.dumps(fact)) + 2
        if room < 0:
            break
        kept += 1
    holder[key] = facts[:kept]
    omitted = len(facts) - kept
    if omitted:
        value['evidence_note'] = note.replace(f'{len(facts)} of', f'{omitted} of', 1)
    return json.dumps(value), options, omitted


def ollama_wants_json(system: str) -> bool:
    """Ask Ollama's JSON mode when the instructions require a JSON answer (cloud models follow them without it)."""
    return 'JSON' in (system or '')


CONNECT_RETRY_DELAYS = (1.0, 3.0)  # seconds


def model_unavailable(exc: Exception) -> str:
    """Why the model gave no answer, in words a user can act on; the exception name stays for support."""
    import httpx  # noqa: PLC0415
    name = f'The language model ({llm_provider()})'
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
        return f'{name} could not be reached ({type(exc).__name__}). Try again in a minute; if it continues, check the network or VPN.'
    return f'{name} is unavailable ({type(exc).__name__}).'


async def llm_chat(system: str, prompt: str, max_tokens: int = 1200) -> tuple[str, dict]:
    """One bounded model call. Only a failed connection is retried: the model never received that request."""
    import asyncio  # noqa: PLC0415
    import httpx  # noqa: PLC0415
    for delay in CONNECT_RETRY_DELAYS:
        try:
            return await _llm_chat_once(system, prompt, max_tokens)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            await asyncio.sleep(delay)
    return await _llm_chat_once(system, prompt, max_tokens)


async def _llm_chat_once(system: str, prompt: str, max_tokens: int) -> tuple[str, dict]:
    """One bounded, tool-free model call through the platform's provider clients (Ollama or a cloud provider)."""
    import httpx  # noqa: PLC0415
    from backend.core.llm_providers import CLOUD_PROVIDERS, cloud_settings, post_cloud_chat  # noqa: PLC0415
    from backend.core.ollama_auth import ollama_timeout  # noqa: PLC0415
    provider = llm_provider()
    omitted = 0
    body = {'system': system, 'prompt': prompt, 'stream': False, 'options': {'temperature': 0, 'num_predict': max_tokens}}
    async with httpx.AsyncClient(timeout=ollama_timeout(), trust_env=provider != 'aoi') as client:
        if provider in CLOUD_PROVIDERS:
            model = cloud_settings(provider).model
            result = await post_cloud_chat(client, provider, body)
        else:
            from backend.core.ollama_auth import ollama_generation_route  # noqa: PLC0415
            from . import local_llm  # noqa: PLC0415
            _, model, base, _, headers = local_llm.settings(agent=True)  # the Ollama settings, never the Companion override
            endpoint, operation = ollama_generation_route()
            prompt, options, omitted = fit_to_window(system, prompt, max_tokens)
            payload = {'model': model, 'stream': False, 'options': options, **ollama_keep_alive()}
            if ollama_wants_json(system):
                payload['format'] = 'json'
            payload.update(system=system, prompt=prompt) if operation == 'generate' else payload.update(messages=[{'role': 'system', 'content': system}, {'role': 'user', 'content': prompt}])
            response = await client.post(endpoint, json=payload, headers=headers)
            response.raise_for_status()
            result = response.json()
    text = (result.get('message') or {}).get('content') or result.get('response') or ''
    meta = {'provider': provider, 'name': model}
    if provider not in CLOUD_PROVIDERS and omitted:
        meta['evidence_omitted'] = omitted
    return str(text), meta



def _json_object(text: str) -> dict | None:
    import json  # noqa: PLC0415
    match = re.search(r'\{.*\}', text or '', re.S)
    if not match:
        return None
    try:
        value = json.loads(match.group(0))
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


