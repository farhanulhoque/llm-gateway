"""Failover executor: walk a route's targets until one succeeds.

One loop serves chat, streaming and embeddings. For each target:
  1. ask its circuit breaker for permission (skip instantly if open)
  2. run the call under a timeout
  3. classify the outcome: success / retryable failure / request rejected
and tell the breaker what happened.

Streaming rule: failover is only possible *before the first byte reaches the
client*. `open_stream` therefore pulls the first chunk inside this loop; once it
returns, the caller is committed to that provider.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import asdict, dataclass
from typing import Any, AsyncIterator, Awaitable, Callable, TypeVar

from ..errors import GatewayError
from ..observability import metrics
from ..observability.tracing import span
from ..providers.base import ChatResult, EmbedResult, Provider, ProviderError, StreamChunk
from ..providers.registry import ProviderRegistry
from ..schemas import ChatCompletionRequest
from ..settings import Settings
from .breaker import BreakerState, CircuitBreaker
from .router import LatencyTracker, ResolvedRoute, Target

logger = logging.getLogger("gateway.failover")
T = TypeVar("T")

_STATE_VALUE = {BreakerState.CLOSED: 0, BreakerState.HALF_OPEN: 1, BreakerState.OPEN: 2}


@dataclass
class Attempt:
    provider: str
    model: str
    outcome: str                 # success | error | timeout | circuit_open | rejected
    status: int | None = None
    latency_ms: float = 0.0
    error: str | None = None


class UpstreamRejected(GatewayError):
    """The provider answered and said the request itself is invalid."""

    def __init__(self, error: ProviderError, attempts: list[Attempt]) -> None:
        super().__init__(
            error.status or 400,
            f"Upstream rejected the request: {error.message}",
            type="invalid_request_error",
            code="upstream_rejected",
        )
        self.attempts = attempts


class AllProvidersFailed(GatewayError):
    def __init__(self, route: str, attempts: list[Attempt]) -> None:
        real = [a for a in attempts if a.outcome != "circuit_open"]
        if not real:
            status, code = 503, "all_providers_unavailable"
            message = f"All providers for '{route}' are temporarily unavailable (circuit open)."
        elif real[-1].outcome == "timeout":
            status, code = 504, "upstream_timeout"
            message = f"All providers for '{route}' failed; the last attempt timed out."
        else:
            status, code = 502, "upstream_error"
            message = f"All providers for '{route}' failed."
        super().__init__(
            status, message, type="upstream_error", code=code,
            extra={"attempts": [asdict(a) for a in attempts]},
        )
        self.attempts = attempts


async def _safe_aclose(agen: Any) -> None:
    try:
        await agen.aclose()
    except Exception:  # noqa: BLE001 - best effort cleanup
        pass


class FailoverExecutor:
    def __init__(self, registry: ProviderRegistry, settings: Settings, latency: LatencyTracker) -> None:
        self.registry = registry
        self.settings = settings
        self.latency = latency
        self.breakers: dict[str, CircuitBreaker] = {}

    def breaker(self, provider: str) -> CircuitBreaker:
        breaker = self.breakers.get(provider)
        if breaker is None:
            breaker = CircuitBreaker(
                provider,
                failure_threshold=self.settings.breaker_failure_threshold,
                open_seconds=self.settings.breaker_open_seconds,
                on_transition=self._on_transition,
            )
            self.breakers[provider] = breaker
            metrics.CIRCUIT_STATE.labels(provider).set(0)
        return breaker

    @staticmethod
    def _on_transition(provider: str, state: BreakerState) -> None:
        logger.warning("circuit breaker for %s -> %s", provider, state.value)
        metrics.CIRCUIT_STATE.labels(provider).set(_STATE_VALUE[state])
        metrics.CIRCUIT_TRANSITIONS.labels(provider, state.value).inc()

    # -- public operations ---------------------------------------------------
    async def chat(
        self, route: ResolvedRoute, req: ChatCompletionRequest
    ) -> tuple[ChatResult, Target, list[Attempt]]:
        def timeout_for(provider: Provider) -> float:
            return provider.cfg.timeout_seconds or self.settings.request_timeout_seconds

        return await self._run(route, "chat", lambda p, t: p.chat(t.model, req), timeout_for)

    async def open_stream(
        self, route: ResolvedRoute, req: ChatCompletionRequest
    ) -> tuple[StreamChunk, AsyncIterator[StreamChunk], Target, list[Attempt]]:
        async def call(provider: Provider, target: Target) -> tuple[StreamChunk, AsyncIterator[StreamChunk]]:
            agen = provider.stream(target.model, req)
            try:
                first = await agen.__anext__()
            except StopAsyncIteration:
                raise ProviderError(f"{provider.name} returned an empty stream", kind="protocol") from None
            except BaseException:
                await _safe_aclose(agen)  # also runs on timeout/cancel
                raise
            return first, agen

        (first, agen), target, attempts = await self._run(
            route, "stream", call, lambda p: self.settings.stream_first_chunk_timeout_seconds
        )
        return first, agen, target, attempts

    async def embed(
        self, route: ResolvedRoute, inputs: list[str]
    ) -> tuple[EmbedResult, Target, list[Attempt]]:
        def timeout_for(provider: Provider) -> float:
            return provider.cfg.timeout_seconds or self.settings.request_timeout_seconds

        return await self._run(route, "embed", lambda p, t: p.embed(t.model, inputs), timeout_for)

    # -- the loop ------------------------------------------------------------
    async def _run(
        self,
        route: ResolvedRoute,
        op: str,
        call: Callable[[Provider, Target], Awaitable[T]],
        timeout_for: Callable[[Provider], float],
    ) -> tuple[T, Target, list[Attempt]]:
        attempts: list[Attempt] = []
        deadline = time.monotonic() + self.settings.total_deadline_seconds

        for target in route.targets:
            provider = self.registry.get(target.provider)
            if provider is None:
                continue
            breaker = self.breaker(target.provider)
            if not breaker.allow():
                attempts.append(Attempt(target.provider, target.model, "circuit_open"))
                metrics.PROVIDER_REQUESTS.labels(target.provider, target.model, "circuit_open").inc()
                continue

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                breaker.release()
                break

            started = time.perf_counter()
            outcome = "error"
            status: int | None = None
            error_text: str | None = None
            rejected: ProviderError | None = None
            with span(f"provider.{op}", provider=target.provider, model=target.model) as sp:
                try:
                    async with asyncio.timeout(min(timeout_for(provider), remaining)):
                        result = await call(provider, target)
                except TimeoutError:
                    outcome, error_text = "timeout", "timed out"
                    breaker.record_failure()
                except ProviderError as exc:
                    status, error_text = exc.status, exc.message
                    outcome = "timeout" if exc.kind == "timeout" else "error"
                    if exc.breaker_effect == "failure":
                        breaker.record_failure()
                    elif exc.breaker_effect == "success":
                        breaker.record_success()
                    else:
                        breaker.release()
                    if not exc.retryable:
                        outcome, rejected = "rejected", exc
                except BaseException:
                    breaker.release()  # cancelled: no verdict about the provider
                    raise
                else:
                    outcome = "success"
                    breaker.record_success()
                sp.set_attribute("outcome", outcome)

            attempt = self._finish(target, outcome, started, status, error_text)
            attempts.append(attempt)
            if rejected is not None:
                # The request itself is bad: trying other providers cannot help.
                raise UpstreamRejected(rejected, attempts) from rejected
            if outcome == "success":
                self.latency.observe(target, attempt.latency_ms / 1000)
                if len(attempts) > 1:
                    metrics.FAILOVERS.labels(route.name).inc()
                    logger.info(
                        "failover on route %s: served by %s after %d earlier attempt(s)",
                        route.name, target.provider, len(attempts) - 1,
                    )
                return result, target, attempts
            logger.warning(
                "attempt failed route=%s provider=%s model=%s outcome=%s error=%s",
                route.name, target.provider, target.model, outcome, error_text,
            )

        raise AllProvidersFailed(route.name, attempts)

    @staticmethod
    def _finish(
        target: Target, outcome: str, started: float, status: int | None, error: str | None
    ) -> Attempt:
        elapsed = time.perf_counter() - started
        metrics.PROVIDER_REQUESTS.labels(target.provider, target.model, outcome).inc()
        metrics.PROVIDER_DURATION.labels(target.provider).observe(elapsed)
        return Attempt(target.provider, target.model, outcome, status, round(elapsed * 1000, 2), error)
