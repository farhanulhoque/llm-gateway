"""Request context middleware (pure ASGI).

Written as raw ASGI rather than Starlette's BaseHTTPMiddleware because the
latter wraps the response body and interferes with streaming and cancellation.
"""
from __future__ import annotations

import uuid

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .logging_setup import request_id_var
from .observability import metrics


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = Headers(scope=scope).get("x-request-id", "")
        request_id = incoming[:64] if incoming else f"req_{uuid.uuid4().hex[:24]}"
        scope.setdefault("state", {})["request_id"] = request_id
        token = request_id_var.set(request_id)

        async def send_with_request_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["x-request-id"] = request_id
            await send(message)

        metrics.INFLIGHT.inc()
        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            metrics.INFLIGHT.dec()
            request_id_var.reset(token)
