"""Adapter for OpenAI and every OpenAI-compatible API (Groq, Together, vLLM, ...).

Because our canonical format *is* the OpenAI shape, this adapter is a near
pass-through: swap the model name, forward, and read the first choice back.
"""
from __future__ import annotations

import json
import os
from contextlib import aclosing
from typing import Any, AsyncIterator

import httpx

from ..config import ProviderConfig
from ..schemas import ChatCompletionRequest
from ..settings import Settings
from .base import ChatResult, EmbedResult, HTTPProvider, ProviderError, StreamChunk, Usage


def _usage(raw: Any) -> Usage | None:
    if not isinstance(raw, dict):
        return None
    return Usage(
        prompt_tokens=int(raw.get("prompt_tokens") or 0),
        completion_tokens=int(raw.get("completion_tokens") or 0),
    )


class OpenAICompatProvider(HTTPProvider):
    type = "openai"
    supports_tools = True

    def __init__(
        self,
        name: str,
        cfg: ProviderConfig,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        headers = {}
        api_key = os.environ.get(cfg.api_key_env or "", "")
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        super().__init__(
            name,
            cfg,
            settings,
            base_url=cfg.base_url or "https://api.openai.com/v1",
            headers=headers,
            transport=transport,
        )

    async def chat(self, model: str, req: ChatCompletionRequest) -> ChatResult:
        payload = req.to_upstream(model)
        payload["stream"] = False
        payload.pop("stream_options", None)
        data = await self._post_json("/chat/completions", payload)
        try:
            choice = data["choices"][0]
            message = choice["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"{self.name} returned a malformed completion", kind="protocol") from exc
        return ChatResult(
            message=message,
            finish_reason=choice.get("finish_reason") or "stop",
            usage=_usage(data.get("usage")),
        )

    async def stream(self, model: str, req: ChatCompletionRequest) -> AsyncIterator[StreamChunk]:
        payload = req.to_upstream(model)
        payload["stream"] = True
        if self.cfg.stream_usage:
            # Without this, OpenAI-style streams carry no token counts at all.
            payload["stream_options"] = {**(payload.get("stream_options") or {}), "include_usage": True}
        else:
            payload.pop("stream_options", None)

        async with aclosing(self._post_stream("/chat/completions", payload)) as lines:
            async for line in lines:
                if not line.startswith("data:"):
                    continue  # comments / keep-alives / blank separators
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    obj = json.loads(data)
                except ValueError:
                    continue
                if isinstance(obj.get("error"), dict):
                    raise ProviderError(
                        f"{self.name} stream error: {obj['error'].get('message', 'unknown')}",
                        kind="http",
                    )
                usage = _usage(obj.get("usage"))
                choices = obj.get("choices") or []
                if choices:
                    choice = choices[0]
                    yield StreamChunk(
                        delta=choice.get("delta") or {},
                        finish_reason=choice.get("finish_reason"),
                        usage=usage,
                    )
                elif usage:
                    yield StreamChunk(usage=usage)

    async def embed(self, model: str, inputs: list[str]) -> EmbedResult:
        data = await self._post_json("/embeddings", {"model": model, "input": inputs})
        try:
            items = sorted(data["data"], key=lambda item: item.get("index", 0))
            vectors = [item["embedding"] for item in items]
        except (KeyError, TypeError) as exc:
            raise ProviderError(f"{self.name} returned malformed embeddings", kind="protocol") from exc
        usage = data.get("usage") or {}
        return EmbedResult(vectors=vectors, prompt_tokens=int(usage.get("prompt_tokens") or 0))
