"""Gateway and token-based approval identity with loopback-only demo bypass."""
from __future__ import annotations

import base64
import hmac
import json
import os
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, Request



def _gateway_header(request, name: str) -> str:
    """Gateway identity header; also accepts the name used by gateway policies registered before the EIF rename."""
    return request.headers.get("x-eif-" + name) or request.headers.get("x-depo-" + name) or ""

def require_active_token(token_env: str) -> None:
    """Optional server-controlled expiration, shared or per credential."""
    expiry = os.getenv(token_env + '_EXPIRES_AT') or os.getenv('EIF_TOKEN_EXPIRES_AT', '')
    if not expiry:
        return
    try:
        deadline = datetime.fromisoformat(expiry.replace('Z', '+00:00'))
        if deadline.tzinfo is None:
            raise ValueError('timezone required')
    except ValueError:
        raise HTTPException(503, 'API key expiration configuration is invalid') from None
    if datetime.now(timezone.utc) >= deadline:
        raise HTTPException(401, 'API key has expired; contact the deployment administrator')


def token_actor(token_env: str, fallback: str) -> str:
    actor = os.getenv(token_env + '_ACTOR', '').strip()
    if not actor and os.getenv('EIF_REQUIRE_TOKEN_ACTOR', '').lower() == 'true':
        raise HTTPException(503, 'Server-assigned API key actor is not configured')
    return actor or fallback


def _request_api_key(request: Request) -> str:
    authorization = request.headers.get('authorization', '')
    if authorization.lower().startswith('bearer '):
        return authorization[7:]
    return request.headers.get('x-api-key', '')


def _require_trusted_gateway(request: Request) -> None:
    """Make header-based Entra identity safe only behind a known gateway hop.

    APIM validates the JWT; services receive its normalized principal header.
    Accepting that header from an arbitrary network client would permit identity
    spoofing, so production must explicitly allow-list the gateway addresses.
    """
    configured = {
        item.strip() for item in os.getenv("EIF_TRUSTED_GATEWAY_IPS", "").split(",")
        if item.strip()
    }
    client_host = request.client.host if request.client else ""
    if not configured:
        raise HTTPException(503, "Entra gateway trust is not configured")
    if client_host not in configured:
        raise HTTPException(403, "Request did not originate from a trusted API gateway")


def service_write_identity(request: Request, *, token_env: str, default_actor: str) -> str:
    """Authorize service-to-service write calls using a bearer token.

    Multipart endpoints cannot carry the JSON approval fields used by
    :func:`approval_identity`, so publication boundaries use this explicit
    header contract instead.
    """
    mode = os.getenv("AUTH_MODE", "token").lower()
    if mode == "disabled":
        client_host = request.client.host if request.client else ""
        if os.getenv("EIF_ALLOW_INSECURE_LOCAL_AUTH", "").lower() != "true" or client_host not in {"127.0.0.1", "::1"}:
            raise HTTPException(403, "Disabled authentication is allowed only for an explicitly enabled loopback-only process")
        return default_actor
    if mode == "entra":
        # Gateway identity is still required in enterprise mode.
        _require_trusted_gateway(request)
        return approval_identity(request, {}, token_env=token_env)
    from .credentials import uses_postgres, verify_key
    if uses_postgres():
        return verify_key(token_env, _request_api_key(request))
    require_active_token(token_env)
    expected = os.getenv(token_env, "").strip()
    supplied = _request_api_key(request)
    if not expected or not supplied or not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(403, "A valid service write token is required")
    return token_actor(token_env, default_actor)


def recorded_approver(credential_actor: str, payload: dict[str, Any]) -> str:
    """Name the human approver for a token-authorized decision.

    The verified credential proves the caller may approve. In token mode the
    caller names the person, so the audit trail shows that person rather than
    the credential's bound actor. Entra and disabled modes keep the identity
    they already established.
    """
    if os.getenv("AUTH_MODE", "token").lower() in {"entra", "disabled"}:
        return credential_actor
    declared = payload.get("approved_by")
    if isinstance(declared, str) and 0 < len(declared.strip()) <= 128:
        return declared.strip()
    return credential_actor


def approval_identity(request: Request, payload: dict[str, Any], *, token_env: str) -> str:
    mode = os.getenv("AUTH_MODE", "token").lower()
    if mode == "disabled":
        client_host = request.client.host if request.client else ""
        if os.getenv("EIF_ALLOW_INSECURE_LOCAL_AUTH", "").lower() != "true" or client_host not in {"127.0.0.1", "::1"}:
            raise HTTPException(403, "Disabled authentication is allowed only for an explicitly enabled loopback-only process")
        return str(payload.get("approved_by") or "local-development")
    if mode != "entra":
        from .credentials import uses_postgres, verify_key
        if uses_postgres() and mode != 'disabled':
            return verify_key(token_env, payload.get('approval_token') or _request_api_key(request))
        require_active_token(token_env)
        expected = os.getenv(token_env, "").strip()
        supplied = payload.get('approval_token') or _request_api_key(request)
        if expected and isinstance(supplied, str) and hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
            # A shared key identifies a credential, never an arbitrary name in JSON.
            return token_actor(token_env, 'credential:' + token_env)
        raise HTTPException(403, "A valid approval credential is required")
    _require_trusted_gateway(request)
    encoded = request.headers.get("x-ms-client-principal", "")
    principal: dict[str, Any] = {}
    if encoded:
        try:
            principal = json.loads(base64.b64decode(encoded).decode("utf-8"))
        except Exception as exc:
            raise HTTPException(401, "Gateway-verified Entra principal is invalid") from exc
    identity = str(principal.get("userDetails") or principal.get("name") or _gateway_header(request, "principal-id") or "")
    roles = {str(role) for role in principal.get("userRoles", [])}
    roles.update(role.strip() for role in _gateway_header(request, "roles").split(",") if role.strip())
    required = os.getenv("REQUIRED_APPROVER_ROLE", "DataProduct.Approver")
    if not identity or required not in roles:
        raise HTTPException(403, "Authenticated principal lacks the required approver role")
    return identity


CHANGE_CONTROL_PROFILE = 'CHANGE_CONTROL_READ_TOKEN'


def change_control_identity(request: Request) -> str | None:
    """Return the Change Control actor when the caller presents its own read profile, else None.

    The profile grants only the corrective-handoff read. It is not a graph read
    key, so it cannot satisfy graph_read_identity, and GRAPH_READ_TOKEN cannot
    satisfy this check.
    """
    supplied = _request_api_key(request)
    if not supplied:
        return None
    from .credentials import uses_postgres, verify_key
    if uses_postgres():
        try:
            return verify_key(CHANGE_CONTROL_PROFILE, supplied)
        except HTTPException as exc:
            if exc.status_code in {401, 403}:
                return None
            raise
    expected = os.getenv(CHANGE_CONTROL_PROFILE, "").strip()
    if expected and hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
        require_active_token(CHANGE_CONTROL_PROFILE)
        return token_actor(CHANGE_CONTROL_PROFILE, 'change-control')
    return None


def graph_read_identity(request: Request) -> str:
    """Authorize graph reads for local, bootstrap-token, or gateway-Entra profiles."""
    mode = os.getenv("AUTH_MODE", "token").lower()
    from .credentials import uses_postgres, verify_key
    if mode == 'token' and uses_postgres():
        return verify_key('GRAPH_READ_TOKEN', _request_api_key(request))
    # Internal service-to-service reads use the same narrowly scoped graph
    # token in every authentication profile. Gateway identity remains required
    # for browser requests in Entra mode, while backend GraphQL aggregation can
    # call the data-pipeline and data-product services without spoofing a user.
    expected = os.getenv("GRAPH_READ_TOKEN", "").strip()
    supplied = _request_api_key(request)
    if expected and supplied and hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
        require_active_token('GRAPH_READ_TOKEN')
        return token_actor('GRAPH_READ_TOKEN', 'service-token-reader')
    if mode == "disabled":
        client_host = request.client.host if request.client else ""
        if os.getenv("EIF_ALLOW_INSECURE_LOCAL_AUTH", "").lower() != "true" or client_host not in {"127.0.0.1", "::1"}:
            raise HTTPException(403, "Disabled authentication is allowed only for an explicitly enabled loopback-only process")
        return "local-development"
    if mode != "entra":
        if not expected:
            raise HTTPException(503, "GRAPH_READ_TOKEN is not configured in the running service; configure the deployment environment and restart services")
        if not supplied:
            raise HTTPException(403, "Graph read Authorization header is missing; check browser credential selection and gateway forwarding")
        raise HTTPException(403, "Graph read key does not match the running service GRAPH_READ_TOKEN; check the environment file used at startup and restart services after changes")
    _require_trusted_gateway(request)
    encoded = request.headers.get("x-ms-client-principal", "")
    try:
        principal = json.loads(base64.b64decode(encoded).decode("utf-8")) if encoded else {}
    except Exception as exc:
        raise HTTPException(401, "Gateway-verified Entra principal is invalid") from exc
    identity = str(principal.get("userDetails") or principal.get("name") or _gateway_header(request, "principal-id") or "")
    roles = {str(role) for role in principal.get("userRoles", [])}
    roles.update(role.strip() for role in _gateway_header(request, "roles").split(",") if role.strip())
    required = os.getenv("GRAPH_READER_ROLE", "Graph.Reader")
    if not identity or required not in roles:
        raise HTTPException(403, "Authenticated principal lacks the required graph reader role")
    return identity
