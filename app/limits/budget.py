"""Per-team monthly spend tracking and hard budget cutoffs.

The usage table is the source of truth, but summing it on every request would
be slow. So each team's month-to-date spend is kept as a counter in the KV
store (Redis INCRBYFLOAT is atomic), seeded from the database the first time a
team is seen in a period.

"Hard cutoff" precisely: once recorded spend >= budget, no new request is
admitted. A request's cost is only known when it finishes, so requests already
in flight at that moment still complete; overshoot is bounded by their cost.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from ..storage.db import Database, month_start
from ..storage.kv import KV

logger = logging.getLogger("gateway.budget")
_COUNTER_TTL_SECONDS = 40 * 24 * 3600  # outlives the month it belongs to


class SpendTracker:
    def __init__(self, kv: KV, db: Database) -> None:
        self.kv = kv
        self.db = db
        self._seeded: set[str] = set()

    @staticmethod
    def _key(team_id: str, now: datetime) -> str:
        return f"gw:spend:{team_id}:{now:%Y-%m}"

    async def _ensure_seeded(self, team_id: str, now: datetime) -> str:
        key = self._key(team_id, now)
        if key not in self._seeded:
            if await self.kv.get(key) is None:
                seed = await self.db.spend_since(team_id, month_start(now))
                # SETNX: if another instance seeded concurrently, keep theirs.
                await self.kv.setnx(key, repr(seed), ttl=_COUNTER_TTL_SECONDS)
            self._seeded.add(key)
        return key

    async def get(self, team_id: str) -> float:
        now = datetime.now(timezone.utc)
        try:
            key = await self._ensure_seeded(team_id, now)
            value = await self.kv.get(key)
            if value is not None:
                return float(value)
            self._seeded.discard(key)  # counter vanished (e.g. Redis flush): reseed next time
        except Exception:  # noqa: BLE001
            logger.exception("spend counter unavailable; falling back to the database")
        # Budgets guard money, so on a KV failure fall back to the slow exact sum
        # rather than failing open.
        return await self.db.spend_since(team_id, month_start(now))

    async def add(self, team_id: str, amount: float) -> None:
        if amount <= 0:
            return
        now = datetime.now(timezone.utc)
        try:
            key = await self._ensure_seeded(team_id, now)
            await self.kv.incrbyfloat(key, amount)
        except Exception:  # noqa: BLE001
            logger.exception("failed to add %.8f to spend counter of %s", amount, team_id)
