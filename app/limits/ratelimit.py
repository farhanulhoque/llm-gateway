"""Token-bucket rate limiting.

A bucket holds up to `capacity` tokens and refills at `rate` tokens/second.
Each request takes one token; an empty bucket means "rate limited". Compared
with a fixed counter per minute this allows short bursts (up to capacity) while
enforcing the average rate, and has no boundary effect where 2x the limit
slips through around the minute rollover.

Why a Lua script: the algorithm is read-modify-write (read tokens, refill,
subtract, write). Done as separate Redis commands from several gateway
instances, two requests can both read "1 token left" and both pass. Redis runs
a script atomically, so the whole check is one indivisible step.

A request may be subject to several buckets (its key and its team). They are
checked in one script, all-or-nothing: a token is only consumed if every
bucket allows the request.
"""
from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass
from typing import Callable

from ..observability import metrics

logger = logging.getLogger("gateway.ratelimit")


@dataclass(frozen=True)
class Bucket:
    key: str
    capacity: float     # max burst
    rate: float         # tokens per second


@dataclass(frozen=True)
class RateDecision:
    allowed: bool
    remaining: float = 0.0
    retry_after: float = 0.0


TOKEN_BUCKET_LUA = """
-- KEYS: one per bucket.  ARGV: cost, then (capacity, rate) per bucket.
local t = redis.call('TIME')              -- Redis' clock: one time source for all gateways
local now = tonumber(t[1]) + tonumber(t[2]) / 1000000
local cost = tonumber(ARGV[1])
local allowed = 1
local retry_after = 0
local tokens = {}

for i = 1, #KEYS do
  local capacity = tonumber(ARGV[2 * i])
  local rate = tonumber(ARGV[2 * i + 1])
  local state = redis.call('HMGET', KEYS[i], 'tokens', 'ts')
  local current = tonumber(state[1])
  local ts = tonumber(state[2])
  if current == nil then
    current = capacity                    -- first sight of this bucket: start full
    ts = now
  end
  current = math.min(capacity, current + math.max(0, now - ts) * rate)
  tokens[i] = current
  if current < cost then
    allowed = 0
    retry_after = math.max(retry_after, (cost - current) / rate)
  end
end

local remaining = math.huge
for i = 1, #KEYS do
  local capacity = tonumber(ARGV[2 * i])
  local rate = tonumber(ARGV[2 * i + 1])
  local current = tokens[i]
  if allowed == 1 then current = current - cost end
  remaining = math.min(remaining, current)
  redis.call('HSET', KEYS[i], 'tokens', current, 'ts', now)
  -- idle buckets expire once they would be full again anyway
  redis.call('EXPIRE', KEYS[i], math.ceil(capacity / rate) + 60)
end

-- Lua numbers are truncated to integers on return, so send strings.
return {allowed, tostring(remaining), tostring(retry_after)}
"""


class MemoryRateLimiter:
    """Same algorithm, in-process. Correct for a single gateway instance only."""

    backend = "memory"

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._state: dict[str, tuple[float, float]] = {}

    async def acquire(self, buckets: list[Bucket], cost: float = 1.0) -> RateDecision:
        if not buckets:
            return RateDecision(True, math.inf, 0.0)
        # No `await` below: on a single event loop this block cannot interleave
        # with another request, so it is atomic without a lock.
        now = self._clock()
        current: list[float] = []
        allowed = True
        retry_after = 0.0
        for bucket in buckets:
            tokens, ts = self._state.get(bucket.key, (bucket.capacity, now))
            tokens = min(bucket.capacity, tokens + max(0.0, now - ts) * bucket.rate)
            current.append(tokens)
            if tokens < cost:
                allowed = False
                retry_after = max(retry_after, (cost - tokens) / bucket.rate)
        remaining = math.inf
        for bucket, tokens in zip(buckets, current):
            if allowed:
                tokens -= cost
            remaining = min(remaining, tokens)
            self._state[bucket.key] = (tokens, now)
        return RateDecision(allowed, remaining, retry_after)


class RedisRateLimiter:
    backend = "redis"

    def __init__(self, client: object) -> None:
        self._script = client.register_script(TOKEN_BUCKET_LUA)  # type: ignore[attr-defined]
        self._last_error_log = 0.0

    async def acquire(self, buckets: list[Bucket], cost: float = 1.0) -> RateDecision:
        if not buckets:
            return RateDecision(True, math.inf, 0.0)
        args: list[float] = [cost]
        for bucket in buckets:
            args += [bucket.capacity, bucket.rate]
        try:
            allowed, remaining, retry_after = await self._script(
                keys=[b.key for b in buckets], args=args
            )
        except Exception:  # noqa: BLE001
            # Fail OPEN: if Redis is down we prefer serving traffic unthrottled
            # over turning a rate-limiter outage into a full gateway outage.
            metrics.LIMITER_ERRORS.inc()
            if time.monotonic() - self._last_error_log > 10:      # don't flood the log during an outage
                self._last_error_log = time.monotonic()
                logger.exception("rate limiter backend error; failing open")
            return RateDecision(True, math.inf, 0.0)
        return RateDecision(bool(int(allowed)), float(remaining), float(retry_after))
