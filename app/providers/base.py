"""Provider abstraction.

Every upstream (OpenAI, Anthropic, Ollama, ...) is hidden behind the same small
interface. The rest of the gateway only ever talks to `Provider`, which is what
makes failover and routing possible: targets are interchangeable.
"""
from __future__ import annotations

import abc
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Literal

import httpx

from ..config import ProviderConfig
from ..schemas import ChatCompletionRequest
from ..settings import Settings


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    estimated: bool = False  # True when the provider did not report usage

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass
class ChatResult:
    message: dict[str, Any]          # OpenAI-shaped assistant message
    finish_reason: str = "stop"
    usage: Usage | None = None


@dataclass
class StreamChunk:
    delta: dict[str, Any] = field(default_factory=dict)   # OpenAI-shaped delta
    finish_reason: str | None = None
    usage: Usage | None = None


@dataclass
class EmbedResult:
    vectors: list[list[float]]
    prompt_tokens: int = 0


BreakerEffect = Literal["failure", "success", "none"]


class ProviderError(Exception):
    """A failed upstream call, classified for the failover loop.

    retryable       -> may another provider succeed with the same request?
    breaker_effect  -> how the circuit breaker should count this outcome
    """

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        kind: str = "http",          # http | timeout | connection | protocol | unsupported
        retryable: bool = True,
        breaker_effect: BreakerEffect | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.kind = kind
        self.retryable = retryable
        if breaker_effect is None:
            # A non-retryable error means the provider answered and judged the
            # *request* bad, so the provider itself is healthy.
            breaker_effect = "failure" if retryable else "success"
        self.breaker_effect: BreakerEffect = breaker_effect


# The request itself is malformed; no other provider will accept it either.
_NON_RETRYABLE_STATUS = {400, 413, 422}


def http_error(provider: str, status: int, body: str) -> ProviderError:
    snippet = " ".join(body.split())[:300]
    return ProviderError(
        f"{provider} returned HTTP {status}: {snippet}",
        status=status,
        kind="http",
        retryable=status not in _NON_RETRYABLE_STATUS,
    )


class Provider(abc.ABC):
    type: str = "base"
    supports_tools: bool = False

    def __init__(self, name: str, cfg: ProviderConfig) -> None:
        self.name = name
        self.cfg = cfg
        if cfg.supports_tools is not None:
            self.supports_tools = cfg.supports_tools

    @abc.abstractmethod
    async def chat(self, model: str, req: ChatCompletionRequest) -> ChatResult: ...

    @abc.abstractmethod
    def stream(self, model: str, req: ChatCompletionRequest) -> AsyncIterator[StreamChunk]: ...

    async def embed(self, model: str, inputs: list[str]) -> EmbedResult:
        raise ProviderError(
            f"{self.name} does not support embeddings",
            kind="unsupported",
            breaker_effect="none",
        )

    async def aclose(self) -> None:
        return None


class HTTPProvider(Provider):
    """Shared plumbing for providers reached over HTTP.

    One pooled AsyncClient per provider: connection reuse (keep-alive) matters a
    lot for a proxy, because a TLS handshake per request would dominate overhead.
    """

    def __init__(
        self,
        name: str,
        cfg: ProviderConfig,
        settings: Settings,
        *,
        base_url: str,
        headers: dict[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(name, cfg)
        read_timeout = cfg.timeout_seconds or settings.request_timeout_seconds
        self._stream_timeout = httpx.Timeout(
            connect=settings.connect_timeout_seconds,
            read=settings.stream_idle_timeout_seconds,
            write=30.0,
            pool=settings.connect_timeout_seconds,
        )
        self.client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers=headers or {},
            timeout=httpx.Timeout(
                connect=settings.connect_timeout_seconds,
                read=read_timeout,
                write=30.0,
                pool=settings.connect_timeout_seconds,
            ),
            limits=httpx.Limits(max_connections=500, max_keepalive_connections=100),
            transport=transport,
        )

    async def aclose(self) -> None:
        await self.client.aclose()

    async def _post_json(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            resp = await self.client.post(path, json=payload)
        except httpx.TimeoutException as exc:
            raise ProviderError(f"{self.name} timed out: {exc!r}", kind="timeout") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"{self.name} connection error: {exc!r}", kind="connection") from exc
        if resp.status_code >= 400:
            raise http_error(self.name, resp.status_code, resp.text)
        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderError(f"{self.name} returned non-JSON body", kind="protocol") from exc
        if not isinstance(data, dict):
            raise ProviderError(f"{self.name} returned unexpected JSON", kind="protocol")
        return data

    async def _post_stream(self, path: str, payload: dict[str, Any]) -> AsyncIterator[str]:
        """POST and yield response lines, mapping transport failures to ProviderError."""
        try:
            async with self.client.stream(
                "POST", path, json=payload, timeout=self._stream_timeout
            ) as resp:
                if resp.status_code >= 400:
                    body = (await resp.aread()).decode("utf-8", errors="replace")
                    raise http_error(self.name, resp.status_code, body)
                async for line in resp.aiter_lines():
                    yield line
        except httpx.TimeoutException as exc:
            raise ProviderError(f"{self.name} stream timed out: {exc!r}", kind="timeout") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"{self.name} stream error: {exc!r}", kind="connection") from exc
