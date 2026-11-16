"""Server-sent events: format, failover boundary, mid-stream failure, accounting."""
from tests.conftest import ADMIN, AUTH, chat_body, parse_sse


async def test_stream_format(gw_client):
    client, _ = gw_client
    resp = await client.post("/v1/chat/completions", json=chat_body("one two three", stream=True), headers=AUTH)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(resp.text)
    assert events[-1] == "[DONE]"
    chunks = events[:-1]
    assert all(c["object"] == "chat.completion.chunk" for c in chunks)
    assert len({c["id"] for c in chunks}) == 1
    assert chunks[0]["choices"][0]["delta"]["role"] == "assistant"
    text = "".join(c["choices"][0]["delta"].get("content", "") for c in chunks if c["choices"])
    assert "one two three" in text
    assert chunks[-1]["choices"][0]["finish_reason"] == "stop"
    assert all("usage" not in c for c in chunks)      # not requested


async def test_stream_includes_usage_when_requested(gw_client):
    client, _ = gw_client
    body = chat_body("hi", stream=True, stream_options={"include_usage": True})
    events = parse_sse((await client.post("/v1/chat/completions", json=body, headers=AUTH)).text)
    usage_chunk = events[-2]
    assert usage_chunk["choices"] == [] and usage_chunk["usage"]["total_tokens"] > 0


async def test_failover_before_first_chunk(gw_client):
    client, gw = gw_client
    gw.registry.get("flaky").set_fault(mode="error", status=503)
    resp = await client.post("/v1/chat/completions", json=chat_body(model="ha", stream=True), headers=AUTH)
    assert resp.status_code == 200
    assert resp.headers["x-gateway-provider"] == "backup"
    assert parse_sse(resp.text)[-1] == "[DONE]"


async def test_stream_first_chunk_timeout_fails_over(gw_client):
    client, gw = gw_client
    gw.registry.get("flaky").set_fault(mode="timeout")
    resp = await client.post("/v1/chat/completions", json=chat_body(model="ha", stream=True), headers=AUTH)
    assert resp.headers["x-gateway-provider"] == "backup"


async def test_all_providers_down_is_a_normal_http_error_not_a_stream(gw_client):
    client, gw = gw_client
    gw.registry.get("flaky").set_fault(mode="error", status=500)
    resp = await client.post("/v1/chat/completions", json=chat_body(model="solo", stream=True), headers=AUTH)
    assert resp.status_code == 502
    assert resp.headers["content-type"].startswith("application/json")


async def test_midstream_failure_emits_error_event_and_does_not_fail_over(gw_client):
    client, gw = gw_client
    gw.registry.get("flaky").set_fault(mode="midstream", fail_after_chunks=2)
    body = chat_body("alpha beta gamma delta", model="ha", stream=True)
    resp = await client.post("/v1/chat/completions", json=body, headers=AUTH)
    assert resp.status_code == 200                      # headers were already sent
    events = parse_sse(resp.text)
    assert events[-1]["error"]["code"] == "stream_interrupted"
    assert "[DONE]" not in events
    assert gw.registry.get("backup").calls == 0         # no second answer was started
    await gw.drain()
    assert gw.executor.breaker("flaky").consecutive_failures == 1


async def test_stream_usage_is_recorded(gw_client):
    client, gw = gw_client
    await client.post("/v1/chat/completions", json=chat_body(stream=True), headers=AUTH)
    await gw.drain()
    usage = (await client.get("/admin/usage", headers=ADMIN)).json()
    assert usage["total_requests"] == 1 and usage["total_cost_usd"] > 0
    assert usage["data"][0]["completion_tokens"] > 0
