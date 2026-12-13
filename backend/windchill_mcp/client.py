"""Streamable-HTTP MCP client for the Windchill MCP server (APIM-published).

Flow: initialize -> notifications/initialized -> tools/call, reusing the Mcp-Session-Id the server returns.
Credentials are passed in by the caller (APIM subscription key, bearer token); this module never reads or logs them.
"""
from __future__ import annotations

import json
from typing import Any

import httpx

PROTOCOL_VERSION = '2025-06-18'
CLIENT_INFO = {'name': 'eif', 'version': '1'}


class WindchillMCPError(RuntimeError):
    """The server returned an error, an unusable response, or was not reachable."""


def _parse(response: httpx.Response, request_id: int | None) -> dict[str, Any] | None:
    """Parse a JSON or text/event-stream response and return the JSON-RPC message with the given id."""
    if response.status_code >= 400:
        # The server's own reason (first line, no headers), so an operator can tell a gateway fault from a Windchill one.
        reason = ' '.join((response.text or '').split())[:160]
        raise WindchillMCPError(f'Windchill MCP returned HTTP {response.status_code}' + (f': {reason}' if reason else '.'))
    if request_id is None:
        return None
    content_type = response.headers.get('content-type', '')
    if 'text/event-stream' in content_type:
        for line in response.text.splitlines():
            if line.startswith('data:'):
                try:
                    message = json.loads(line[5:].strip() or 'null')
                except ValueError as exc:
                    raise WindchillMCPError('Windchill MCP returned a stream event that is not JSON.') from exc
                if isinstance(message, dict) and message.get('id') == request_id:
                    return message
        raise WindchillMCPError('Windchill MCP stream ended without a response.')
    try:
        message = response.json()
    except ValueError as exc:
        raise WindchillMCPError('Windchill MCP returned a response that is not JSON.') from exc
    if not isinstance(message, dict) or message.get('id') != request_id:
        raise WindchillMCPError('Windchill MCP returned an unexpected response.')
    return message


_DECODED_HEADERS = {'content-encoding', 'content-length', 'transfer-encoding'}


async def _post(client: httpx.AsyncClient, url: str, headers: dict[str, str], body: dict[str, Any], limit: int) -> httpx.Response:
    """POST and read the body only up to `limit` bytes. Stops reading as soon as the limit is passed."""
    async with client.stream('POST', url, headers=headers, json=body) as response:
        chunks: list[bytes] = []
        size = 0
        async for chunk in response.aiter_bytes():
            size += len(chunk)
            if size > limit:
                raise WindchillMCPError('Windchill MCP response is larger than the configured limit.')
            chunks.append(chunk)
        # aiter_bytes() yields decoded bytes, so drop the encoding headers that describe the wire format.
        kept = {key: value for key, value in response.headers.items() if key.lower() not in _DECODED_HEADERS}
        return httpx.Response(response.status_code, headers=kept, content=b''.join(chunks))


async def call_tool(url: str, name: str, arguments: dict[str, Any], headers: dict[str, str], *,
                    timeout_seconds: float = 60, max_response_bytes: int = 8 * 1024 * 1024,
                    transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    """Call one Windchill MCP tool and return its result object (content, structuredContent, isError)."""
    base = {'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream', **headers}
    async with httpx.AsyncClient(timeout=timeout_seconds, transport=transport) as client:
        try:
            init = await _post(client, url, base, {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                                                   'params': {'protocolVersion': PROTOCOL_VERSION, 'capabilities': {}, 'clientInfo': CLIENT_INFO}},
                               max_response_bytes)
            if init.status_code >= 500:
                # No tool has run yet, so this is the connection and not a request Windchill refused.
                raise WindchillMCPError(f'Windchill MCP returned HTTP {init.status_code} when connecting: the gateway answered, but the '
                                        'Windchill server behind it may be stopped or unreachable. Gateway reply: '
                                        + (' '.join((init.text or '').split())[:120] or 'empty'))
            message = _parse(init, 1)
            if message is None or 'error' in message:
                raise WindchillMCPError('Windchill MCP initialize failed.')
            session = init.headers.get('mcp-session-id')
            session_headers = {**base, 'MCP-Protocol-Version': PROTOCOL_VERSION, **({'Mcp-Session-Id': session} if session else {})}
            await _post(client, url, session_headers, {'jsonrpc': '2.0', 'method': 'notifications/initialized'}, max_response_bytes)
            call = await _post(client, url, session_headers, {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
                                                              'params': {'name': name, 'arguments': arguments}}, max_response_bytes)
        except httpx.HTTPError as exc:
            raise WindchillMCPError(f'Windchill MCP is not reachable ({type(exc).__name__}).') from exc
    message = _parse(call, 2)
    if 'error' in message:
        error = message['error'] or {}
        raise WindchillMCPError(f"Windchill MCP error {error.get('code')}: {str(error.get('message', ''))[:300]}")
    result = message.get('result')
    if not isinstance(result, dict):
        raise WindchillMCPError('Windchill MCP returned no result.')
    return result
