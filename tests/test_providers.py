"""Provider adapters against faked upstream servers speaking each wire format.

No real network: httpx.MockTransport plays OpenAI / Anthropic / Ollama. These
tests pin down the *translation*: what we send upstream and how we read replies.
"""
import json

import httpx
import pytest

from app.config import ProviderConfig
from app.providers.anthropic import AnthropicProvider
from app.providers.base import ProviderError
from app.providers.ollama import OllamaProvider
from app.providers.openai_compat import OpenAICompatProvider
from app.schemas import ChatCompletionRequest
from app.settings import Settings

SETTINGS = Settings(redis_url="", semantic_cache_enabled=False)


def request(**extra) -> ChatCompletionRequest:
    return ChatCompletionRequest.model_validate(
        {
            "model": "public-name",
            "messages": [
                {"role": "system", "content": "Be brief."},
                {"role": "user", "content": "Hello"},
            ],
            **extra,
        }
    )


def sse(*events: str) -> bytes:
    return "".join(f"{e}\n\n" for e in events).encode()


async def collect(agen):
    return [chunk async for chunk in agen]


# ----------------------------------------------------------------- OpenAI-compatible
async def test_openai_chat_passthrough(monkeypatch):
    monkeypatch.setenv("TEST_OPENAI_KEY", "sk-upstream")
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"], seen["auth"], seen["body"] = str(req.url), req.headers["authorization"], json.loads(req.content)
        return httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": "Hi!"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 9, "completion_tokens": 2, "total_tokens": 11},
        })

    provider = OpenAICompatProvider(
        "openai", ProviderConfig(type="openai", base_url="https://api.example.com/v1", api_key_env="TEST_OPENAI_KEY"),
        SETTINGS, transport=httpx.MockTransport(handler),
    )
    result = await provider.chat("gpt-x", request(temperature=0.3, seed=7))
    assert seen["url"] == "https://api.example.com/v1/chat/completions"
    assert seen["auth"] == "Bearer sk-upstream"
    assert seen["body"]["model"] == "gpt-x"                       # upstream model, not the public name
    assert seen["body"]["temperature"] == 0.3 and seen["body"]["seed"] == 7 and seen["body"]["stream"] is False
    assert result.message["content"] == "Hi!"
    assert (result.usage.prompt_tokens, result.usage.completion_tokens) == (9, 2)


async def test_openai_stream_parsing_and_usage():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, content=sse(
            ": keep-alive comment",
            'data: {"choices":[{"delta":{"role":"assistant","content":""},"finish_reason":null}]}',
            'data: {"choices":[{"delta":{"content":"Hel"},"finish_reason":null}]}',
            'data: {"choices":[{"delta":{"content":"lo"},"finish_reason":null}]}',
            'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
            'data: {"choices":[],"usage":{"prompt_tokens":5,"completion_tokens":2}}',
            "data: [DONE]",
        ))

    provider = OpenAICompatProvider("o", ProviderConfig(type="openai", base_url="https://x/v1"), SETTINGS, transport=httpx.MockTransport(handler))
    chunks = await collect(provider.stream("m", request()))
    assert seen["body"]["stream"] is True and seen["body"]["stream_options"] == {"include_usage": True}
    assert "".join(c.delta.get("content", "") for c in chunks) == "Hello"
    assert chunks[-2].finish_reason == "stop"
    assert chunks[-1].usage.prompt_tokens == 5 and chunks[-1].usage.completion_tokens == 2


@pytest.mark.parametrize("status,retryable", [(400, False), (422, False), (401, True), (404, True), (429, True), (500, True), (503, True)])
async def test_http_errors_are_classified(status, retryable):
    provider = OpenAICompatProvider(
        "o", ProviderConfig(type="openai", base_url="https://x/v1"), SETTINGS,
        transport=httpx.MockTransport(lambda req: httpx.Response(status, json={"error": {"message": "nope"}})),
    )
    with pytest.raises(ProviderError) as info:
        await provider.chat("m", request())
    assert info.value.status == status and info.value.retryable is retryable
    with pytest.raises(ProviderError):
        await collect(provider.stream("m", request()))


async def test_connection_errors_and_timeouts_are_retryable():
    def refuse(req):
        raise httpx.ConnectError("refused")

    def slow(req):
        raise httpx.ReadTimeout("slow")

    for handler, kind in ((refuse, "connection"), (slow, "timeout")):
        provider = OpenAICompatProvider("o", ProviderConfig(type="openai", base_url="https://x/v1"), SETTINGS, transport=httpx.MockTransport(handler))
        with pytest.raises(ProviderError) as info:
            await provider.chat("m", request())
        assert info.value.kind == kind and info.value.retryable


async def test_openai_embeddings():
    def handler(req):
        return httpx.Response(200, json={
            "data": [{"index": 1, "embedding": [0.3, 0.4]}, {"index": 0, "embedding": [0.1, 0.2]}],
            "usage": {"prompt_tokens": 6},
        })

    provider = OpenAICompatProvider("o", ProviderConfig(type="openai", base_url="https://x/v1"), SETTINGS, transport=httpx.MockTransport(handler))
    result = await provider.embed("e", ["a", "b"])
    assert result.vectors == [[0.1, 0.2], [0.3, 0.4]] and result.prompt_tokens == 6   # re-ordered by index


# ----------------------------------------------------------------- Anthropic
async def test_anthropic_request_translation(monkeypatch):
    monkeypatch.setenv("TEST_ANTHROPIC_KEY", "sk-ant")
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"], seen["headers"], seen["body"] = str(req.url), req.headers, json.loads(req.content)
        return httpx.Response(200, json={
            "content": [{"type": "text", "text": "Bon"}, {"type": "text", "text": "jour"}],
            "stop_reason": "max_tokens", "usage": {"input_tokens": 12, "output_tokens": 3},
        })

    provider = AnthropicProvider("anthropic", ProviderConfig(type="anthropic", api_key_env="TEST_ANTHROPIC_KEY"), SETTINGS, transport=httpx.MockTransport(handler))
    req = ChatCompletionRequest.model_validate({
        "model": "x", "temperature": 1.7, "top_p": 0.9, "stop": "END", "max_tokens": 50,
        "messages": [
            {"role": "system", "content": "Be brief."},
            {"role": "user", "content": "Hi"},
            {"role": "user", "content": [{"type": "text", "text": "again"}]},
            {"role": "assistant", "content": "Yes?"},
            {"role": "user", "content": "Say hello in French"},
        ],
    })
    result = await provider.chat("claude-x", req)
    body = seen["body"]
    assert seen["url"] == "https://api.anthropic.com/v1/messages"
    assert seen["headers"]["x-api-key"] == "sk-ant" and seen["headers"]["anthropic-version"] == "2023-06-01"
    assert body["system"] == "Be brief."                             # system lifted out of messages
    assert body["messages"] == [
        {"role": "user", "content": "Hi\n\nagain"},                  # consecutive user turns merged
        {"role": "assistant", "content": "Yes?"},
        {"role": "user", "content": "Say hello in French"},
    ]
    assert body["max_tokens"] == 50 and body["temperature"] == 1.0   # clamped to Anthropic's range
    assert "top_p" not in body and body["stop_sequences"] == ["END"]
    assert result.message == {"role": "assistant", "content": "Bonjour"}
    assert result.finish_reason == "length"
    assert (result.usage.prompt_tokens, result.usage.completion_tokens) == (12, 3)


async def test_anthropic_requires_max_tokens_so_a_default_is_sent():
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn", "usage": {}})

    provider = AnthropicProvider("a", ProviderConfig(type="anthropic", default_max_tokens=777), SETTINGS, transport=httpx.MockTransport(handler))
    await provider.chat("claude-x", request())
    assert seen["body"]["max_tokens"] == 777


async def test_anthropic_stream_event_translation():
    def handler(req):
        return httpx.Response(200, content=sse(
            'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":10}}}',
            'event: content_block_start\ndata: {"type":"content_block_start","index":0}',
            'event: ping\ndata: {"type":"ping"}',
            'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Bon"}}',
            'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"type":"text_delta","text":"jour"}}',
            'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":4}}',
            'event: message_stop\ndata: {"type":"message_stop"}',
        ))

    provider = AnthropicProvider("a", ProviderConfig(type="anthropic"), SETTINGS, transport=httpx.MockTransport(handler))
    chunks = await collect(provider.stream("claude-x", request()))
    assert chunks[0].delta == {"role": "assistant", "content": ""}
    assert "".join(c.delta.get("content", "") for c in chunks) == "Bonjour"
    assert chunks[-1].finish_reason == "stop"
    assert (chunks[-1].usage.prompt_tokens, chunks[-1].usage.completion_tokens) == (10, 4)


async def test_anthropic_midstream_error_event_raises():
    def handler(req):
        return httpx.Response(200, content=sse(
            'data: {"type":"message_start","message":{"usage":{"input_tokens":1}}}',
            'data: {"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}}',
        ))

    provider = AnthropicProvider("a", ProviderConfig(type="anthropic"), SETTINGS, transport=httpx.MockTransport(handler))
    with pytest.raises(ProviderError, match="Overloaded"):
        await collect(provider.stream("claude-x", request()))


async def test_anthropic_unsupported_conversation_does_not_blame_the_provider():
    provider = AnthropicProvider("a", ProviderConfig(type="anthropic"), SETTINGS, transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    req = ChatCompletionRequest.model_validate({"model": "x", "messages": [{"role": "assistant", "content": "I start"}]})
    with pytest.raises(ProviderError) as info:
        await provider.chat("claude-x", req)
    assert info.value.retryable and info.value.breaker_effect == "none"


# ----------------------------------------------------------------- Ollama
async def test_ollama_request_translation_and_usage():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"], seen["body"] = str(req.url), json.loads(req.content)
        return httpx.Response(200, json={
            "message": {"role": "assistant", "content": "Hello!"}, "done": True, "done_reason": "stop",
            "prompt_eval_count": 14, "eval_count": 3,
        })

    provider = OllamaProvider("ollama", ProviderConfig(type="ollama", base_url="http://localhost:11434"), SETTINGS, transport=httpx.MockTransport(handler))
    result = await provider.chat("llama3.1:8b", request(temperature=0.2, max_tokens=64, stop=["\n"], seed=1, response_format={"type": "json_object"}))
    body = seen["body"]
    assert seen["url"] == "http://localhost:11434/api/chat"
    assert body["model"] == "llama3.1:8b" and body["stream"] is False
    assert body["messages"][0] == {"role": "system", "content": "Be brief."}
    assert body["options"] == {"temperature": 0.2, "num_predict": 64, "stop": ["\n"], "seed": 1}   # nested, renamed
    assert body["format"] == "json"
    assert result.message["content"] == "Hello!"
    assert (result.usage.prompt_tokens, result.usage.completion_tokens) == (14, 3)


async def test_ollama_ndjson_stream():
    lines = [
        {"message": {"role": "assistant", "content": "Hel"}, "done": False},
        {"message": {"role": "assistant", "content": "lo"}, "done": False},
        {"message": {"role": "assistant", "content": ""}, "done": True, "done_reason": "length", "prompt_eval_count": 7, "eval_count": 2},
    ]
    body = "".join(json.dumps(line) + "\n" for line in lines).encode()
    provider = OllamaProvider("o", ProviderConfig(type="ollama"), SETTINGS, transport=httpx.MockTransport(lambda r: httpx.Response(200, content=body)))
    chunks = await collect(provider.stream("m", request()))
    assert chunks[0].delta == {"content": "Hel", "role": "assistant"}
    assert "".join(c.delta.get("content", "") for c in chunks) == "Hello"
    assert chunks[-1].finish_reason == "length"
    assert (chunks[-1].usage.prompt_tokens, chunks[-1].usage.completion_tokens) == (7, 2)


async def test_ollama_missing_model_is_retryable_404():
    provider = OllamaProvider("o", ProviderConfig(type="ollama"), SETTINGS, transport=httpx.MockTransport(lambda r: httpx.Response(404, json={"error": "model 'x' not found"})))
    with pytest.raises(ProviderError) as info:
        await provider.chat("x", request())
    assert info.value.status == 404 and info.value.retryable


async def test_ollama_embeddings():
    seen = {}

    def handler(req):
        seen["url"], seen["body"] = str(req.url), json.loads(req.content)
        return httpx.Response(200, json={"embeddings": [[1.0, 0.0], [0.0, 1.0]], "prompt_eval_count": 4})

    provider = OllamaProvider("o", ProviderConfig(type="ollama"), SETTINGS, transport=httpx.MockTransport(handler))
    result = await provider.embed("nomic-embed-text", ["a", "b"])
    assert seen["url"].endswith("/api/embed") and seen["body"] == {"model": "nomic-embed-text", "input": ["a", "b"]}
    assert result.vectors == [[1.0, 0.0], [0.0, 1.0]] and result.prompt_tokens == 4
