"""Tiny key-value abstraction with two backends.

RedisKV  - shared state: required as soon as you run more than one gateway
           instance (rate limits, spend counters and the cache must agree).
MemoryKV - in-process dict with the same interface, so the gateway runs with
           zero infrastructure for development and tests.
"""
from __future__ import annotations

import time
from collections import OrderedDict
from typing import Callable, Protocol


class KV(Protocol):
    backend: str

    async def get(self, key: str) -> str | None: ...
    async def set(self, key: str, value: str, ttl: float | None = None) -> None: ...
    async def setnx(self, key: str, value: str, ttl: float | None = None) -> bool: ...
    async def incrbyfloat(self, key: str, amount: float) -> float: ...
    async def delete_prefix(self, prefix: str) -> int: ...
    async def ping(self) -> bool: ...
    async def close(self) -> None: ...


class MemoryKV:
    backend = "memory"

    def __init__(self, max_entries: int = 50_000, clock: Callable[[], float] = time.monotonic) -> None:
        self._data: OrderedDict[str, tuple[str, float | None]] = OrderedDict()
        self._max = max_entries
        self._clock = clock

    def _live(self, key: str) -> str | None:
        item = self._data.get(key)
        if item is None:
            return None
        value, expires = item
        if expires is not None and expires <= self._clock():
            del self._data[key]
            return None
        return value

    async def get(self, key: str) -> str | None:
        value = self._live(key)
        if value is not None:
            self._data.move_to_end(key)  # LRU bookkeeping
        return value

    async def set(self, key: str, value: str, ttl: float | None = None) -> None:
        self._data[key] = (value, self._clock() + ttl if ttl else None)
        self._data.move_to_end(key)
        while len(self._data) > self._max:
            self._data.popitem(last=False)  # evict least recently used

    async def setnx(self, key: str, value: str, ttl: float | None = None) -> bool:
        if self._live(key) is not None:
            return False
        await self.set(key, value, ttl)
        return True

    async def incrbyfloat(self, key: str, amount: float) -> float:
        current = self._live(key)
        expires = self._data[key][1] if current is not None else None
        new = float(current or 0.0) + amount
        self._data[key] = (repr(new), expires)
        return new

    async def delete_prefix(self, prefix: str) -> int:
        keys = [k for k in self._data if k.startswith(prefix)]
        for key in keys:
            del self._data[key]
        return len(keys)

    async def ping(self) -> bool:
        return True

    async def close(self) -> None:
        return None


class RedisKV:
    backend = "redis"

    def __init__(self, url: str) -> None:
        import redis.asyncio as redis

        # A *blocking* pool: when all connections are busy a caller waits for
        # one instead of failing. Redis commands take microseconds, so a small
        # pool serves thousands of requests per second.
        pool = redis.BlockingConnectionPool.from_url(
            url, decode_responses=True, max_connections=50, timeout=2.0,
            socket_connect_timeout=2.0, socket_timeout=2.0,
        )
        self.client = redis.Redis(connection_pool=pool)

    async def get(self, key: str) -> str | None:
        return await self.client.get(key)

    async def set(self, key: str, value: str, ttl: float | None = None) -> None:
        await self.client.set(key, value, px=int(ttl * 1000) if ttl else None)

    async def setnx(self, key: str, value: str, ttl: float | None = None) -> bool:
        return bool(await self.client.set(key, value, nx=True, px=int(ttl * 1000) if ttl else None))

    async def incrbyfloat(self, key: str, amount: float) -> float:
        return float(await self.client.incrbyfloat(key, amount))

    async def delete_prefix(self, prefix: str) -> int:
        deleted = 0
        # SCAN iterates incrementally; KEYS would block Redis on a large keyspace.
        async for key in self.client.scan_iter(match=prefix + "*", count=500):
            deleted += await self.client.delete(key)
        return deleted

    async def ping(self) -> bool:
        try:
            return bool(await self.client.ping())
        except Exception:  # noqa: BLE001
            return False

    async def close(self) -> None:
        await self.client.aclose()
