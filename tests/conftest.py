"""Shared fixtures: a fully wired gateway running in-process against mock providers."""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

import httpx
import pytest

import app.settings  # noqa: F401  (loads .env once)

# Tests must not inherit a developer's .env / shell configuration.
for _name in list(os.environ):
    if _name.startswith("GATEWAY_"):
        del os.environ[_name]

from app.config import GatewayConfig  # noqa: E402
from app.gateway import Gateway  # noqa: E402
from app.main import create_app  # noqa: E402
from app.settings import Settings  # noqa: E402

API_KEY = "sk-gw-test"
ADMIN_KEY = "admin-test"
AUTH = {"Authorization": f"Bearer {API_KEY}"}
ADMIN = {"Authorization": f"Bearer {ADMIN_KEY}"}


def make_config() -> GatewayConfig:
    return GatewayConfig.model_validate(
        {
            "providers": {
                "mock": {"type": "mock"},
                "backup": {"type": "mock"},
                "flaky": {"type": "fault"},
            },
            "models": {
                "mock": {"targets": ["mock/m1"]},
                "ha": {"targets": ["flaky/m1", "backup/m1"]},
                "solo": {"targets": ["flaky/m1"]},
                "judge": {"targets": ["backup/judge"]},
                "embed": {"kind": "embedding", "targets": ["mock/e1"]},
                "cheap": {"strategy": "cheapest", "targets": ["flaky/m1", "mock/m1", "backup/m1"]},
            },
            "pricing": {
                # exaggerated prices so budgets trip quickly in tests
                "mock": {"m1": {"input": 1000.0, "output": 1000.0}},
                "flaky": {"m1": {"input": 5000.0, "output": 5000.0}},
                "backup": {"m1": {"input": 2000.0, "output": 2000.0}, "judge": {"input": 100.0, "output": 100.0}},
            },
        }
    )


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = dict(
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}",
        redis_url="",
        admin_key=ADMIN_KEY,
        bootstrap_key=API_KEY,
        bootstrap_team="default",
        log_level="WARNING",
        default_team_rpm=0,
        request_timeout_seconds=0.5,
        stream_first_chunk_timeout_seconds=0.5,
        breaker_failure_threshold=3,
        breaker_open_seconds=30.0,
        cache_enabled=False,
        semantic_cache_enabled=False,
        usage_flush_interval_seconds=0.05,
        otel_enabled=False,
    )
    values.update(overrides)
    return Settings(**values)


@asynccontextmanager
async def running_gateway(
    tmp_path: Path, config: GatewayConfig | None = None, **settings_overrides: Any
) -> AsyncIterator[tuple[httpx.AsyncClient, Gateway]]:
    app = create_app(make_settings(tmp_path, **settings_overrides), config or make_config())
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://gateway") as client:
            yield client, app.state.gw


@pytest.fixture
async def gw_client(tmp_path: Path) -> AsyncIterator[tuple[httpx.AsyncClient, Gateway]]:
    async with running_gateway(tmp_path) as pair:
        yield pair


def chat_body(content: str = "hello", model: str = "mock", **extra: Any) -> dict[str, Any]:
    return {"model": model, "messages": [{"role": "user", "content": content}], **extra}


def parse_sse(text: str) -> list[Any]:
    """Split an SSE body into decoded data payloads ('[DONE]' stays a string)."""
    import json

    events = []
    for block in text.split("\n\n"):
        block = block.strip()
        if block.startswith("data:"):
            data = block[5:].strip()
            events.append(data if data == "[DONE]" else json.loads(data))
    return events
