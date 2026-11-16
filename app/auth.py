"""API-key authentication.

Flow: Authorization: Bearer <key>  ->  SHA-256  ->  lookup  ->  AuthContext.
Lookups are cached in-process for a short TTL so the database is not hit on
every request; the price is that a revoked key or changed limit can take up to
that TTL to apply on *other* gateway instances (this instance invalidates its
cache immediately on admin changes).
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from .storage.db import Database, hash_key


@dataclass(frozen=True)
class AuthContext:
    key_id: str
    key_name: str
    team_id: str
    team_name: str
    team_rpm: int | None
    team_burst: int | None
    key_rpm: int | None
    monthly_budget_usd: float | None


class Authenticator:
    def __init__(self, db: Database, ttl: float = 30.0, max_entries: int = 10_000) -> None:
        self.db = db
        self.ttl = ttl
        self.max_entries = max_entries
        self._cache: dict[str, tuple[float, AuthContext | None]] = {}

    def invalidate(self) -> None:
        self._cache.clear()

    async def authenticate(self, raw_key: str) -> AuthContext | None:
        digest = hash_key(raw_key)
        now = time.monotonic()
        cached = self._cache.get(digest)
        if cached and cached[0] > now:
            return cached[1]

        found = await self.db.find_key(digest)
        context: AuthContext | None = None
        if found is not None:
            key, team = found
            if key.revoked_at is None:
                context = AuthContext(
                    key_id=key.id, key_name=key.name, team_id=team.id, team_name=team.name,
                    team_rpm=team.rpm, team_burst=team.burst, key_rpm=key.rpm,
                    monthly_budget_usd=team.monthly_budget_usd,
                )
        if len(self._cache) >= self.max_entries:
            self._cache.clear()  # crude bound; also caps memory used by invalid-key probes
        # Invalid keys are cached too (negative caching) so a flood of bad keys
        # cannot hammer the database.
        self._cache[digest] = (now + self.ttl, context)
        return context
