"""Adapter for Ollama's native API (/api/chat, /api/embed).

Ollama also exposes an OpenAI-compatible endpoint (you could point a
`type: openai` provider at http://localhost:11434/v1). The native API is used
here because it always reports exact token counts and uses a different wire
format (options object, NDJSON streaming), which exercises the abstraction.
Scope: text chat + embeddings.
"""
from __future__ import annotations

import json
from contextlib import aclosing
from typing import Any, AsyncIterator

import httpx

from ..config import ProviderConfig
from ..schemas import ChatCompletionRequest, content_text
from ..settings import Settings
from .base import ChatResult, EmbedResult, HTTPProvider, ProviderError, StreamChunk, Usage

_ROLE_MAP = {"developer": "system"}


class OllamaProvider(HTTPProvider):
    type = "ollama"
    supports_tools = False

    def __init__(
        self,
        name: str,
        cfg: ProviderConfig,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(
            name, cfg, settings, base_url=cfg.base_url or "http://localhost:11434", transport=transport
        )

    def _translate(self, model: str, req: ChatCompletionRequest, *, stream: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "stream": stream,
            "messages": [
                {"role": _ROLE_MAP.get(m.role, m.role), "content": content_text(m.content)}
                for m in req.messages
            ],
        }
        # OpenAI puts sampling params at the top level; Ollama nests them in "options".
        options: dict[str, Any] = {}
        if req.temperature is not None:
            options["temperature"] = req.temperature
        if req.top_p is not None:
            options["top_p"] = req.top_p
        if req.effective_max_tokens() is not None:
            options["num_predict"] = req.effective_max_tokens()
        if req.stop:
            options["stop"] = [req.stop] if isinstance(req.stop, str) else list(req.stop)
        extra = req.model_extra or {}
        if extra.get("seed") is not None:
            options["seed"] = extra["seed"]
        if options:
            payload["options"] = options
        response_format = extra.get("response_format")
        if isinstance(response_format, dict) and response_format.get("type") == "json_object":
            payload["format"] = "json"
        return payload

    @staticmethod
    def _usage(obj: dict[str, Any]) -> Usage:
        return Usage(
            prompt_tokens=int(obj.get("prompt_eval_count") or 0),
            completion_tokens=int(obj.get("eval_count") or 0),
        )

    async def chat(self, model: str, req: ChatCompletionRequest) -> ChatResult:
        data = await self._post_json("/api/chat", self._translate(model, req, stream=False))
        message = data.get("message")
        if not isinstance(message, dict):
            raise ProviderError(f"{self.name} returned a malformed chat response", kind="protocol")
        return ChatResult(
            message={"role": "assistant", "content": message.get("content") or ""},
            finish_reason="length" if data.get("done_reason") == "length" else "stop",
            usage=self._usage(data),
        )

    async def stream(self, model: str, req: ChatCompletionRequest) -> AsyncIterator[StreamChunk]:
        payload = self._translate(model, req, stream=True)
        first = True
        # Ollama streams newline-delimited JSON, not SSE.
        async with aclosing(self._post_stream("/api/chat", payload)) as lines:
            async for line in lines:
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if obj.get("error"):
                    raise ProviderError(f"{self.name} stream error: {obj['error']}", kind="http")
                content = (obj.get("message") or {}).get("content") or ""
                if content or first:
                    delta: dict[str, Any] = {"content": content}
                    if first:
                        delta["role"] = "assistant"
                        first = False
                    yield StreamChunk(delta=delta)
                if obj.get("done"):
                    yield StreamChunk(
                        finish_reason="length" if obj.get("done_reason") == "length" else "stop",
                        usage=self._usage(obj),
                    )
                    break

    async def embed(self, model: str, inputs: list[str]) -> EmbedResult:
        data = await self._post_json("/api/embed", {"model": model, "input": inputs})
        vectors = data.get("embeddings")
        if not isinstance(vectors, list) or len(vectors) != len(inputs):
            raise ProviderError(f"{self.name} returned malformed embeddings", kind="protocol")
        return EmbedResult(vectors=vectors, prompt_tokens=int(data.get("prompt_eval_count") or 0))
