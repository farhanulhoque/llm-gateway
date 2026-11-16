"""Adapter for the Anthropic Messages API.

This is where the abstraction earns its keep. Differences from the OpenAI shape:
  * the system prompt is a top-level field, not a message
  * max_tokens is mandatory
  * roles must be user/assistant and the first message must be a user message
  * the reply is a list of content blocks, and usage uses different field names
  * streaming uses typed SSE events instead of uniform chunks
Scope: text chat. Tool calls and images are not translated (see docs).
"""
from __future__ import annotations

import json
import os
from contextlib import aclosing
from typing import Any, AsyncIterator

import httpx

from ..config import ProviderConfig
from ..schemas import ChatCompletionRequest, content_text
from ..settings import Settings
from .base import ChatResult, HTTPProvider, ProviderError, StreamChunk, Usage

_FINISH_REASONS = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "max_tokens": "length",
    "tool_use": "tool_calls",
}


class AnthropicProvider(HTTPProvider):
    type = "anthropic"
    supports_tools = False

    def __init__(
        self,
        name: str,
        cfg: ProviderConfig,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(
            name,
            cfg,
            settings,
            base_url=cfg.base_url or "https://api.anthropic.com",
            headers={
                "x-api-key": os.environ.get(cfg.api_key_env or "", ""),
                "anthropic-version": "2023-06-01",
            },
            transport=transport,
        )

    def _translate(self, model: str, req: ChatCompletionRequest, *, stream: bool) -> dict[str, Any]:
        system_parts: list[str] = []
        messages: list[dict[str, str]] = []
        for message in req.messages:
            text = content_text(message.content)
            if message.role in ("system", "developer"):
                if text:
                    system_parts.append(text)
                continue
            if not text:
                continue  # Anthropic rejects empty content
            role = "assistant" if message.role == "assistant" else "user"
            if messages and messages[-1]["role"] == role:
                messages[-1]["content"] += "\n\n" + text  # merge consecutive same-role turns
            else:
                messages.append({"role": role, "content": text})

        if not messages or messages[0]["role"] != "user":
            # A property of *this* provider's API, not a failure of the provider:
            # let failover try the next target and leave the breaker alone.
            raise ProviderError(
                f"{self.name}: conversation must start with a user message",
                kind="unsupported",
                breaker_effect="none",
            )

        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": req.effective_max_tokens() or self.cfg.default_max_tokens,
            "messages": messages,
        }
        if system_parts:
            payload["system"] = "\n\n".join(system_parts)
        # Anthropic's temperature range is 0..1 (OpenAI's is 0..2), and newer
        # models reject temperature and top_p together: prefer temperature.
        if req.temperature is not None:
            payload["temperature"] = min(req.temperature, 1.0)
        elif req.top_p is not None:
            payload["top_p"] = req.top_p
        if req.stop:
            payload["stop_sequences"] = [req.stop] if isinstance(req.stop, str) else list(req.stop)
        if stream:
            payload["stream"] = True
        return payload

    async def chat(self, model: str, req: ChatCompletionRequest) -> ChatResult:
        data = await self._post_json("/v1/messages", self._translate(model, req, stream=False))
        try:
            text = "".join(
                block.get("text", "") for block in data["content"] if block.get("type") == "text"
            )
        except (KeyError, TypeError, AttributeError) as exc:
            raise ProviderError(f"{self.name} returned a malformed message", kind="protocol") from exc
        usage = data.get("usage") or {}
        return ChatResult(
            message={"role": "assistant", "content": text},
            finish_reason=_FINISH_REASONS.get(data.get("stop_reason") or "", "stop"),
            usage=Usage(
                prompt_tokens=int(usage.get("input_tokens") or 0),
                completion_tokens=int(usage.get("output_tokens") or 0),
            ),
        )

    async def stream(self, model: str, req: ChatCompletionRequest) -> AsyncIterator[StreamChunk]:
        payload = self._translate(model, req, stream=True)
        prompt_tokens = 0
        completion_tokens = 0
        finish_reason = "stop"
        async with aclosing(self._post_stream("/v1/messages", payload)) as lines:
            async for line in lines:
                if not line.startswith("data:"):
                    continue  # "event:" lines duplicate the type found in the data
                try:
                    obj = json.loads(line[5:].strip())
                except ValueError:
                    continue
                kind = obj.get("type")
                if kind == "message_start":
                    usage = (obj.get("message") or {}).get("usage") or {}
                    prompt_tokens = int(usage.get("input_tokens") or 0)
                    yield StreamChunk(delta={"role": "assistant", "content": ""})
                elif kind == "content_block_delta":
                    delta = obj.get("delta") or {}
                    if delta.get("type") == "text_delta" and delta.get("text"):
                        yield StreamChunk(delta={"content": delta["text"]})
                elif kind == "message_delta":
                    stop_reason = (obj.get("delta") or {}).get("stop_reason")
                    finish_reason = _FINISH_REASONS.get(stop_reason or "", finish_reason)
                    usage = obj.get("usage") or {}
                    completion_tokens = int(usage.get("output_tokens") or completion_tokens)
                elif kind == "error":
                    error = obj.get("error") or {}
                    raise ProviderError(
                        f"{self.name} stream error: {error.get('message', 'unknown')}", kind="http"
                    )
                elif kind == "message_stop":
                    break
        yield StreamChunk(
            finish_reason=finish_reason,
            usage=Usage(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens),
        )
