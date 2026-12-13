"""A short network dropout must not cost the user the AI answer."""
import asyncio

import httpx
import pytest

from backend.agentic_service import bounded_llm


def _run(monkeypatch, outcomes):
    calls = []

    async def once(*_args):
        calls.append(1)
        outcome = outcomes[len(calls) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome, {}

    monkeypatch.setattr(bounded_llm, 'CONNECT_RETRY_DELAYS', (0, 0))
    monkeypatch.setattr(bounded_llm, '_llm_chat_once', once)
    return calls, lambda: asyncio.run(bounded_llm.llm_chat('s', 'p'))


def test_a_failed_connection_is_retried(monkeypatch):
    calls, call = _run(monkeypatch, [httpx.ConnectError('x'), 'answer'])
    assert call()[0] == 'answer' and len(calls) == 2


def test_a_server_that_stays_down_is_reported_after_three_tries(monkeypatch):
    calls, call = _run(monkeypatch, [httpx.ConnectError('secret-host')] * 3)
    with pytest.raises(httpx.ConnectError) as error:
        call()
    message = bounded_llm.model_unavailable(error.value)
    assert len(calls) == 3 and 'could not be reached' in message and 'secret-host' not in message


def test_a_request_the_model_received_is_not_repeated(monkeypatch):
    calls, call = _run(monkeypatch, [httpx.ReadTimeout('x')])
    with pytest.raises(httpx.ReadTimeout):
        call()
    assert len(calls) == 1
