"""Token bucket: algorithm (memory + Redis Lua) and HTTP behaviour."""
import asyncio
import os
import uuid

import pytest

from app.limits.ratelimit import Bucket, MemoryRateLimiter, RedisRateLimiter
from tests.conftest import ADMIN, chat_body, running_gateway

REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")


async def test_burst_then_reject_then_refill():
    now = [0.0]
    limiter = MemoryRateLimiter(clock=lambda: now[0])
    bucket = [Bucket("b", capacity=5, rate=1.0)]
    results = [await limiter.acquire(bucket) for _ in range(6)]
    assert [r.allowed for r in results] == [True] * 5 + [False]
    assert results[-1].retry_after == pytest.approx(1.0)
    now[0] = 2.0                                   # 2 seconds -> 2 tokens back
    assert (await limiter.acquire(bucket)).allowed
    assert (await limiter.acquire(bucket)).allowed
    assert not (await limiter.acquire(bucket)).allowed


async def test_bucket_never_exceeds_capacity():
    now = [0.0]
    limiter = MemoryRateLimiter(clock=lambda: now[0])
    bucket = [Bucket("b", capacity=3, rate=10.0)]
    await limiter.acquire(bucket)
    now[0] = 1000.0                                # a long idle period
    allowed = [(await limiter.acquire(bucket)).allowed for _ in range(4)]
    assert allowed == [True, True, True, False]


async def test_multiple_buckets_are_all_or_nothing():
    limiter = MemoryRateLimiter(clock=lambda: 0.0)
    key = Bucket("key", capacity=1, rate=1.0)
    team = Bucket("team", capacity=10, rate=1.0)
    assert (await limiter.acquire([key, team])).allowed
    assert not (await limiter.acquire([key, team])).allowed     # key bucket is empty
    # the rejected request must not have consumed a team token: 9 left
    assert (await limiter.acquire([team])).remaining == pytest.approx(8.0)


async def _redis_client():
    redis = pytest.importorskip("redis.asyncio")
    client = redis.from_url(REDIS_URL, decode_responses=True)
    try:
        await client.ping()
    except Exception:
        await client.aclose()
        pytest.skip("Redis not available")
    return client


async def test_redis_lua_bucket_basic():
    client = await _redis_client()
    try:
        limiter = RedisRateLimiter(client)
        bucket = [Bucket(f"test:{uuid.uuid4().hex}", capacity=3, rate=0.5)]
        results = [await limiter.acquire(bucket) for _ in range(4)]
        assert [r.allowed for r in results] == [True, True, True, False]
        assert 0 < results[-1].retry_after <= 2.0
        assert results[0].remaining == pytest.approx(2.0, abs=0.05)
    finally:
        await client.aclose()


async def test_redis_lua_bucket_is_atomic_under_concurrency():
    """100 concurrent requests against capacity 10: exactly 10 may pass."""
    client = await _redis_client()
    try:
        limiter = RedisRateLimiter(client)
        bucket = [Bucket(f"test:{uuid.uuid4().hex}", capacity=10, rate=0.001)]
        results = await asyncio.gather(*(limiter.acquire(bucket) for _ in range(100)))
        assert sum(r.allowed for r in results) == 10
    finally:
        await client.aclose()


async def test_redis_multi_bucket_all_or_nothing():
    client = await _redis_client()
    try:
        limiter = RedisRateLimiter(client)
        tag = uuid.uuid4().hex
        key = Bucket(f"test:{{{tag}}}:key", capacity=1, rate=0.001)
        team = Bucket(f"test:{{{tag}}}:team", capacity=10, rate=0.001)
        assert (await limiter.acquire([key, team])).allowed
        assert not (await limiter.acquire([key, team])).allowed
        assert (await limiter.acquire([team])).remaining == pytest.approx(8.0, abs=0.05)
    finally:
        await client.aclose()


async def test_redis_outage_fails_open():
    redis = pytest.importorskip("redis.asyncio")
    client = redis.from_url("redis://localhost:1/0", socket_connect_timeout=0.2)
    limiter = RedisRateLimiter(client)
    decision = await limiter.acquire([Bucket("x", 1, 1.0)])
    assert decision.allowed
    await client.aclose()


async def test_http_429_with_retry_after_and_tenant_isolation(tmp_path):
    async with running_gateway(tmp_path) as (client, _):
        await client.post("/admin/teams", json={"name": "small", "rpm": 60, "burst": 2}, headers=ADMIN)
        small = (await client.post("/admin/keys", json={"team": "small"}, headers=ADMIN)).json()["key"]
        await client.post("/admin/teams", json={"name": "other", "rpm": 60, "burst": 2}, headers=ADMIN)
        other = (await client.post("/admin/keys", json={"team": "other"}, headers=ADMIN)).json()["key"]

        headers = {"Authorization": f"Bearer {small}"}
        codes = [(await client.post("/v1/chat/completions", json=chat_body(), headers=headers)).status_code for _ in range(3)]
        assert codes == [200, 200, 429]
        limited = await client.post("/v1/chat/completions", json=chat_body(), headers=headers)
        assert limited.json()["error"]["code"] == "rate_limit_exceeded"
        assert int(limited.headers["retry-after"]) >= 1

        # A noisy neighbour does not affect another team.
        ok = await client.post("/v1/chat/completions", json=chat_body(), headers={"Authorization": f"Bearer {other}"})
        assert ok.status_code == 200


async def test_per_key_limit_applies_on_top_of_team_limit(tmp_path):
    async with running_gateway(tmp_path) as (client, _):
        await client.post("/admin/teams", json={"name": "t", "rpm": 6000}, headers=ADMIN)
        tight = (await client.post("/admin/keys", json={"team": "t", "rpm": 1}, headers=ADMIN)).json()["key"]
        loose = (await client.post("/admin/keys", json={"team": "t"}, headers=ADMIN)).json()["key"]
        h = {"Authorization": f"Bearer {tight}"}
        assert (await client.post("/v1/chat/completions", json=chat_body(), headers=h)).status_code == 200
        assert (await client.post("/v1/chat/completions", json=chat_body(), headers=h)).status_code == 429
        h2 = {"Authorization": f"Bearer {loose}"}
        assert (await client.post("/v1/chat/completions", json=chat_body(), headers=h2)).status_code == 200


async def test_full_pipeline_on_redis_backend(tmp_path):
    client_check = await _redis_client()
    await client_check.flushdb()
    await client_check.aclose()
    async with running_gateway(tmp_path, redis_url=REDIS_URL, cache_enabled=True) as (client, gw):
        assert gw.kv.backend == "redis"
        await client.post("/admin/teams", json={"name": "r", "rpm": 60, "burst": 2, "monthly_budget_usd": 100}, headers=ADMIN)
        key = (await client.post("/admin/keys", json={"team": "r"}, headers=ADMIN)).json()["key"]
        h = {"Authorization": f"Bearer {key}"}
        first = await client.post("/v1/chat/completions", json=chat_body("redis!"), headers=h)
        second = await client.post("/v1/chat/completions", json=chat_body("redis!"), headers=h)
        third = await client.post("/v1/chat/completions", json=chat_body("redis!"), headers=h)
        assert (first.status_code, second.status_code, third.status_code) == (200, 200, 429)
        assert first.headers["x-gateway-cache"] == "miss" and second.headers["x-gateway-cache"] == "exact"
        teams = (await client.get("/admin/teams", headers=ADMIN)).json()["data"]
        assert next(t for t in teams if t["name"] == "r")["spend_this_month_usd"] > 0
