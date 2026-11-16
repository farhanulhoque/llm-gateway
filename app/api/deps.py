"""FastAPI dependencies: gateway access and authentication."""
from __future__ import annotations

import hmac

from fastapi import Request
from fastapi.security import HTTPBearer

from ..auth import AuthContext
from ..errors import GatewayError
from ..gateway import Gateway


# These exist for the OpenAPI document only: they add the "Authorize" button to
# /docs. The actual checks are require_auth / require_admin below.
api_key_scheme = HTTPBearer(auto_error=False, scheme_name="API key", description="A gateway API key (sk-gw-...)")
admin_key_scheme = HTTPBearer(auto_error=False, scheme_name="Admin key", description="GATEWAY_ADMIN_KEY")


def _gateway(request: Request) -> Gateway:
    return request.app.state.gw


# Dependencies are `async def` on purpose: FastAPI runs plain `def` dependencies
# in a worker thread pool, which adds a thread hop to every single request.
async def get_gateway(request: Request) -> Gateway:
    return _gateway(request)


def _bearer(request: Request) -> str:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


async def require_auth(request: Request) -> AuthContext:
    token = _bearer(request)
    if not token:
        raise GatewayError(
            401, "Missing API key. Send it as 'Authorization: Bearer <key>'.",
            type="invalid_request_error", code="missing_api_key",
        )
    context = await _gateway(request).auth.authenticate(token)
    if context is None:
        raise GatewayError(
            401, "Incorrect API key provided.", type="invalid_request_error", code="invalid_api_key"
        )
    return context


async def require_admin(request: Request) -> None:
    token = _bearer(request) or request.headers.get("x-admin-key", "")
    expected = _gateway(request).settings.admin_key
    # compare_digest: constant-time comparison, so response timing does not leak
    # how many leading characters of the admin key were right.
    if not expected or not hmac.compare_digest(token.encode(), expected.encode()):
        raise GatewayError(401, "Admin key required.", type="invalid_request_error", code="invalid_admin_key")
