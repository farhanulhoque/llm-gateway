"""Application factory.

Run with:   python -m app
       or:  uvicorn app.main:create_app --factory --reload
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import JSONResponse

from .api import admin, ops, playground, v1
from .config import GatewayConfig, load_config
from .errors import GatewayError, error_body
from .gateway import Gateway
from .logging_setup import setup_logging
from .middleware import RequestContextMiddleware
from .observability.tracing import setup_tracing
from .settings import Settings, get_settings

VERSION = "1.0.0"


def create_app(settings: Settings | None = None, config: GatewayConfig | None = None) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(settings.log_level, settings.log_json)
    setup_tracing(settings)
    config = config or load_config(settings.config_path)
    gateway = Gateway(settings, config)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await gateway.start()
        try:
            yield
        finally:
            await gateway.stop()

    app = FastAPI(
        title="LLM Gateway",
        version=VERSION,
        description="OpenAI-compatible LLM proxy: failover, rate limits, budgets, verified caching.",
        lifespan=lifespan,
    )
    app.state.gw = gateway
    app.add_middleware(RequestContextMiddleware)

    @app.exception_handler(GatewayError)
    async def _gateway_error(_: Request, exc: GatewayError) -> JSONResponse:
        return JSONResponse(exc.body(), status_code=exc.status_code, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # OpenAI answers malformed requests with 400 + its error envelope.
        first = exc.errors()[0] if exc.errors() else {}
        location = ".".join(str(part) for part in first.get("loc", []) if part != "body")
        message = f"{first.get('msg', 'Invalid request')}" + (f" (field: {location})" if location else "")
        return JSONResponse(
            error_body(message, "invalid_request_error", "invalid_request", location or None), status_code=400
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(
            error_body(str(exc.detail), "invalid_request_error", f"http_{exc.status_code}"),
            status_code=exc.status_code,
        )

    app.include_router(ops.router)
    app.include_router(v1.router)
    app.include_router(admin.router)
    app.include_router(playground.router)
    app.mount("/static", playground.StaticAssets(directory=playground.STATIC_DIR), name="static")
    return app
