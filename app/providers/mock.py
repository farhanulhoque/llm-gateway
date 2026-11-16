"""In-process providers used for demos, tests and load tests.

MockProvider  - deterministic echo with configurable latency. Lets you measure
                the gateway's own overhead with no network or GPU involved.
FaultProvider - a MockProvider whose failures you control at runtime through
                the admin API. Deterministic fault injection is how the
                failover path and circuit breaker are demonstrated and tested.
"""
from __future__ import annotations

import asyncio
import random
import re
from dataclasses import asdict, dataclass
from typing import AsyncIterator, Callable

from ..config import ProviderConfig
from ..cost import estimate_prompt_tokens, estimate_tokens
from ..schemas import ChatCompletionRequest
from .base import ChatResult, EmbedResult, Provider, ProviderError, StreamChunk, Usage

Responder = Callable[[str, ChatCompletionRequest], str]


class MockProvider(Provider):
    type = "mock"

    def __init__(self, name: str, cfg: ProviderConfig) -> None:
        super().__init__(name, cfg)
        self.responder: Responder | None = None  # tests can script replies
        self.calls = 0

    def _reply(self, model: str, req: ChatCompletionRequest) -> str:
        if self.responder is not None:
            return self.responder(model, req)
        return f"[{self.name}/{model}] Echo: {req.last_user_text()}"

    async def _simulate_latency(self) -> None:
        delay = self.cfg.latency_ms + random.uniform(0, self.cfg.jitter_ms)
        if delay > 0:
            await asyncio.sleep(delay / 1000)

    async def _before_call(self) -> None:
        self.calls += 1
        await self._simulate_latency()

    def _check_midstream(self, chunks_sent: int) -> None:
        return None

    def _usage(self, req: ChatCompletionRequest, text: str) -> Usage:
        return Usage(prompt_tokens=estimate_prompt_tokens(req), completion_tokens=estimate_tokens(text))

    async def chat(self, model: str, req: ChatCompletionRequest) -> ChatResult:
        await self._before_call()
        text = self._reply(model, req)
        return ChatResult(
            message={"role": "assistant", "content": text},
            finish_reason="stop",
            usage=self._usage(req, text),
        )

    async def stream(self, model: str, req: ChatCompletionRequest) -> AsyncIterator[StreamChunk]:
        await self._before_call()
        text = self._reply(model, req)
        pieces = re.findall(r"\S+\s*", text) or [""]
        for index, piece in enumerate(pieces):
            self._check_midstream(index)
            delta = {"content": piece}
            if index == 0:
                delta["role"] = "assistant"
            yield StreamChunk(delta=delta)
            if self.cfg.chunk_delay_ms > 0:
                await asyncio.sleep(self.cfg.chunk_delay_ms / 1000)
        yield StreamChunk(finish_reason="stop", usage=self._usage(req, text))

    async def embed(self, model: str, inputs: list[str]) -> EmbedResult:
        from ..cache.embedder import hash_embed  # local import avoids a cycle

        await self._before_call()
        return EmbedResult(
            vectors=[hash_embed(text).tolist() for text in inputs],
            prompt_tokens=sum(estimate_tokens(text) for text in inputs),
        )


@dataclass
class FaultState:
    mode: str = "none"             # none | error | flaky | timeout | slow | midstream
    fail_rate: float = 0.5         # flaky: probability of failure per call
    status: int = 503              # error/flaky: simulated HTTP status
    extra_latency_ms: float = 2000 # slow: added latency
    fail_after_chunks: int = 2     # midstream: chunks sent before the stream dies


FAULT_MODES = {"none", "error", "flaky", "timeout", "slow", "midstream"}


class FaultProvider(MockProvider):
    type = "fault"

    def __init__(self, name: str, cfg: ProviderConfig) -> None:
        super().__init__(name, cfg)
        self.fault = FaultState()

    def set_fault(self, **changes: object) -> FaultState:
        for key, value in changes.items():
            if value is not None and hasattr(self.fault, key):
                setattr(self.fault, key, value)
        return self.fault

    def describe_fault(self) -> dict[str, object]:
        return asdict(self.fault)

    async def _before_call(self) -> None:
        self.calls += 1
        fault = self.fault
        if fault.mode == "timeout":
            await asyncio.sleep(3600)  # hang until the caller's timeout cancels us
        if fault.mode == "error" or (fault.mode == "flaky" and random.random() < fault.fail_rate):
            await self._simulate_latency()
            raise ProviderError(
                f"{self.name}: injected HTTP {fault.status}",
                status=fault.status,
                retryable=fault.status not in (400, 413, 422),
            )
        if fault.mode == "slow":
            await asyncio.sleep(fault.extra_latency_ms / 1000)
        await self._simulate_latency()

    def _check_midstream(self, chunks_sent: int) -> None:
        if self.fault.mode == "midstream" and chunks_sent >= self.fault.fail_after_chunks:
            raise ProviderError(f"{self.name}: injected mid-stream disconnect", kind="connection")
