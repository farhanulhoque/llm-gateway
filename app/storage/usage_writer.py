"""Asynchronous, batched usage logging.

Writing a database row inside every request would put disk I/O on the hot path
and, with SQLite, serialize all requests behind one writer. Instead requests
drop a record on an in-memory queue (nanoseconds) and one background task
writes them in batches.

Trade-off, stated honestly: records still in the queue are lost if the process
crashes. Budget enforcement does not depend on this log - the spend counter is
updated synchronously - so a crash can lose audit rows, not budget correctness
within a running deployment that uses Redis.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from ..observability import metrics
from .db import Database

logger = logging.getLogger("gateway.usage")


class UsageWriter:
    def __init__(self, db: Database, *, flush_interval: float = 0.5, max_queue: int = 10_000, batch_size: int = 500) -> None:
        self.db = db
        self.flush_interval = flush_interval
        self.batch_size = batch_size
        self._queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=max_queue)
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        self._flush_lock = asyncio.Lock()

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="usage-writer")

    def record(self, row: dict[str, Any]) -> None:
        """Never blocks the request. If the queue is full we shed the record."""
        try:
            self._queue.put_nowait(row)
            metrics.USAGE_QUEUE_DEPTH.set(self._queue.qsize())
        except asyncio.QueueFull:
            metrics.USAGE_DROPPED.inc()

    async def flush(self) -> None:
        async with self._flush_lock:
            batch: list[dict[str, Any]] = []
            while not self._queue.empty():
                batch.append(self._queue.get_nowait())
                if len(batch) >= self.batch_size:
                    await self._write(batch)
                    batch = []
            await self._write(batch)
            metrics.USAGE_QUEUE_DEPTH.set(self._queue.qsize())

    async def _write(self, batch: list[dict[str, Any]]) -> None:
        if not batch:
            return
        try:
            await self.db.insert_usage(batch)
        except Exception:  # noqa: BLE001 - logging must never take the gateway down
            logger.exception("failed to write %d usage records", len(batch))

    async def _run(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.flush_interval)
            except TimeoutError:
                pass
            await self.flush()

    async def stop(self) -> None:
        # Signal instead of cancelling, so a batch being written is never lost.
        self._stop.set()
        if self._task:
            await self._task
        await self.flush()  # drain what is left on shutdown
