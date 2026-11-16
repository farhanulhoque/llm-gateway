"""Failover and circuit breaking through the full HTTP pipeline."""
from tests.conftest import AUTH, chat_body


def set_fault(gw, **kw):
    return gw.registry.get("flaky").set_fault(**kw)


async def test_primary_serves_when_healthy(gw_client):
    client, _ = gw_client
    resp = await client.post("/v1/chat/completions", json=chat_body(model="ha"), headers=AUTH)
    assert resp.headers["x-gateway-provider"] == "flaky"
    assert resp.headers["x-gateway-attempts"] == "1"


async def test_fails_over_on_upstream_error(gw_client):
    client, gw = gw_client
    set_fault(gw, mode="error", status=503)
    resp = await client.post("/v1/chat/completions", json=chat_body(model="ha"), headers=AUTH)
    assert resp.status_code == 200
    assert resp.headers["x-gateway-provider"] == "backup"
    assert resp.headers["x-gateway-attempts"] == "2"


async def test_fails_over_on_timeout(gw_client):
    client, gw = gw_client
    set_fault(gw, mode="timeout")
    resp = await client.post("/v1/chat/completions", json=chat_body(model="ha"), headers=AUTH)
    assert resp.status_code == 200 and resp.headers["x-gateway-provider"] == "backup"


async def test_rate_limited_upstream_triggers_failover(gw_client):
    client, gw = gw_client
    set_fault(gw, mode="error", status=429)
    resp = await client.post("/v1/chat/completions", json=chat_body(model="ha"), headers=AUTH)
    assert resp.status_code == 200 and resp.headers["x-gateway-provider"] == "backup"


async def test_bad_request_is_not_retried_elsewhere(gw_client):
    client, gw = gw_client
    set_fault(gw, mode="error", status=400)
    resp = await client.post("/v1/chat/completions", json=chat_body(model="ha"), headers=AUTH)
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "upstream_rejected"
    assert gw.registry.get("backup").calls == 0
    # ...and a request-level error says nothing bad about the provider's health
    assert gw.executor.breaker("flaky").state.value == "closed"


async def test_all_targets_failing_returns_502_with_attempts(gw_client):
    client, gw = gw_client
    set_fault(gw, mode="error", status=500)
    resp = await client.post("/v1/chat/completions", json=chat_body(model="solo"), headers=AUTH)
    assert resp.status_code == 502
    error = resp.json()["error"]
    assert error["code"] == "upstream_error"
    assert error["attempts"][0]["provider"] == "flaky" and error["attempts"][0]["status"] == 500


async def test_timeout_everywhere_returns_504(gw_client):
    client, gw = gw_client
    set_fault(gw, mode="timeout")
    resp = await client.post("/v1/chat/completions", json=chat_body(model="solo"), headers=AUTH)
    assert resp.status_code == 504 and resp.json()["error"]["code"] == "upstream_timeout"


async def test_breaker_opens_and_dead_provider_is_skipped(gw_client):
    client, gw = gw_client
    set_fault(gw, mode="error", status=500)
    flaky = gw.registry.get("flaky")
    for _ in range(3):  # threshold in the test settings
        await client.post("/v1/chat/completions", json=chat_body(model="ha"), headers=AUTH)
    assert gw.executor.breaker("flaky").state.value == "open"
    calls_when_opened = flaky.calls

    resp = await client.post("/v1/chat/completions", json=chat_body(model="ha"), headers=AUTH)
    assert resp.status_code == 200 and resp.headers["x-gateway-provider"] == "backup"
    assert flaky.calls == calls_when_opened          # not even attempted

    solo = await client.post("/v1/chat/completions", json=chat_body(model="solo"), headers=AUTH)
    assert solo.status_code == 503 and solo.json()["error"]["code"] == "all_providers_unavailable"


async def test_breaker_recovers_through_half_open_probe(gw_client):
    client, gw = gw_client
    breaker = gw.executor.breaker("flaky")
    now = [0.0]
    breaker._clock = lambda: now[0]
    set_fault(gw, mode="error", status=500)
    for _ in range(3):
        await client.post("/v1/chat/completions", json=chat_body(model="ha"), headers=AUTH)
    assert breaker.state.value == "open"

    set_fault(gw, mode="none")       # provider comes back...
    now[0] = 31.0                    # ...and the cool-down has elapsed
    resp = await client.post("/v1/chat/completions", json=chat_body(model="ha"), headers=AUTH)
    assert resp.headers["x-gateway-provider"] == "flaky"
    assert breaker.state.value == "closed"


async def test_cheapest_strategy_orders_by_price(gw_client):
    client, _ = gw_client
    resp = await client.post("/v1/chat/completions", json=chat_body(model="cheap"), headers=AUTH)
    assert resp.headers["x-gateway-provider"] == "mock"   # 1000 < 2000 < 5000


async def test_fastest_strategy_prefers_lower_observed_latency(gw_client):
    from app.core.router import Target

    _, gw = gw_client
    gw.config.models["ha"].strategy = "fastest"
    gw.latency.observe(Target("flaky", "m1"), 2.0)
    gw.latency.observe(Target("backup", "m1"), 0.1)
    assert [t.provider for t in gw.router.resolve("ha").targets] == ["backup", "flaky"]
