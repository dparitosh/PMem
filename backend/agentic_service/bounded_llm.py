"""Bounded, tool-free language-model calls shared by the change-intelligence modules.

Provider selection: CI_LLM_PROVIDER, then USE_LLM, then ollama. Callers keep their own prompts and gate the output.
"""
from __future__ import annotations

import os
import re


def llm_provider() -> str:
    """CI_LLM_PROVIDER selects the model for change intelligence; defaults to the platform's USE_LLM."""
    return (os.getenv('CI_LLM_PROVIDER') or os.getenv('USE_LLM') or 'ollama').strip().lower()


def ollama_request_options(system: str, prompt: str, max_tokens: int) -> dict:
    """Ollama keeps only its default context window (a few thousand tokens) and drops the start of a longer prompt
    without an error; cloud models read the whole prompt. Size the window to the prompt plus the answer, rounded up,
    between 8192 and OLLAMA_NUM_CTX_MAX (default 32768). OLLAMA_NUM_CTX fixes it instead."""
    fixed = os.getenv('OLLAMA_NUM_CTX', '').strip()
    if fixed:
        num_ctx = int(fixed)
    else:
        ceiling = int(os.getenv('OLLAMA_NUM_CTX_MAX', '32768'))
        needed = (len(system or '') + len(prompt or '')) // 3 + int(max_tokens) + 512
        num_ctx = min(max(8192, -(-needed // 2048) * 2048), ceiling)
    return {'temperature': 0, 'num_predict': max_tokens, 'num_ctx': num_ctx}


def ollama_wants_json(system: str) -> bool:
    """Ask Ollama's JSON mode when the instructions require a JSON answer (cloud models follow them without it)."""
    return 'JSON' in (system or '')


async def llm_chat(system: str, prompt: str, max_tokens: int = 1200) -> tuple[str, dict]:
    """One bounded, tool-free model call through the platform's provider clients (Ollama or a cloud provider)."""
    import httpx  # noqa: PLC0415
    from backend.core.llm_providers import CLOUD_PROVIDERS, cloud_settings, post_cloud_chat  # noqa: PLC0415
    from backend.core.ollama_auth import ollama_timeout  # noqa: PLC0415
    provider = llm_provider()
    body = {'system': system, 'prompt': prompt, 'stream': False, 'options': {'temperature': 0, 'num_predict': max_tokens}}
    async with httpx.AsyncClient(timeout=ollama_timeout(), trust_env=provider != 'aoi') as client:
        if provider in CLOUD_PROVIDERS:
            model = cloud_settings(provider).model
            result = await post_cloud_chat(client, provider, body)
        else:
            from backend.core.ollama_auth import ollama_generation_route  # noqa: PLC0415
            from . import local_llm  # noqa: PLC0415
            _, model, base, _, headers = local_llm.settings()
            endpoint, operation = ollama_generation_route()
            payload = {'model': model, 'stream': False, 'options': ollama_request_options(system, prompt, max_tokens)}
            if ollama_wants_json(system):
                payload['format'] = 'json'
            payload.update(system=system, prompt=prompt) if operation == 'generate' else payload.update(messages=[{'role': 'system', 'content': system}, {'role': 'user', 'content': prompt}])
            response = await client.post(endpoint, json=payload, headers=headers)
            response.raise_for_status()
            result = response.json()
    text = (result.get('message') or {}).get('content') or result.get('response') or ''
    return str(text), {'provider': provider, 'name': model}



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


