"""Async database access: engine, sessions and the queries the gateway needs."""
from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import event, func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from .models import ApiKey, Base, Team, UsageRecord

KEY_PREFIX = "sk-gw-"


def hash_key(raw: str) -> str:
    """SHA-256 of the API key.

    A fast hash is correct here (unlike for passwords): keys are 256 bits of
    randomness, so they cannot be brute-forced, and auth is on the hot path.
    """
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def generate_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def month_start(now: datetime | None = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


class Database:
    def __init__(self, url: str) -> None:
        self.url = url
        self.engine: AsyncEngine = create_async_engine(url, pool_pre_ping=True)
        if url.startswith("sqlite"):
            @event.listens_for(self.engine.sync_engine, "connect")
            def _sqlite_pragmas(dbapi_conn: Any, _record: Any) -> None:
                cursor = dbapi_conn.cursor()
                cursor.execute("PRAGMA journal_mode=WAL")    # readers don't block the writer
                cursor.execute("PRAGMA busy_timeout=30000")  # wait instead of 'database is locked'
                cursor.execute("PRAGMA synchronous=NORMAL")
                cursor.close()
        self.session = async_sessionmaker(self.engine, expire_on_commit=False)

    async def init(self) -> None:
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    async def close(self) -> None:
        await self.engine.dispose()

    # -- teams ---------------------------------------------------------------
    async def create_team(
        self, name: str, monthly_budget_usd: float | None = None,
        rpm: int | None = None, burst: int | None = None,
    ) -> Team:
        team = Team(id=new_id("team"), name=name, monthly_budget_usd=monthly_budget_usd, rpm=rpm, burst=burst)
        async with self.session() as s:
            s.add(team)
            await s.commit()
        return team

    async def get_team(self, id_or_name: str) -> Team | None:
        async with self.session() as s:
            result = await s.execute(
                select(Team).where((Team.id == id_or_name) | (Team.name == id_or_name))
            )
            return result.scalars().first()

    async def list_teams(self) -> list[Team]:
        async with self.session() as s:
            return list((await s.execute(select(Team).order_by(Team.created_at))).scalars())

    async def update_team(self, team_id: str, values: dict[str, Any]) -> Team | None:
        async with self.session() as s:
            await s.execute(update(Team).where(Team.id == team_id).values(**values))
            await s.commit()
        return await self.get_team(team_id)

    # -- keys ----------------------------------------------------------------
    async def create_key(
        self, team_id: str, name: str, rpm: int | None = None, raw_key: str | None = None
    ) -> tuple[ApiKey, str]:
        raw = raw_key or generate_key()
        key = ApiKey(
            id=new_id("key"), team_id=team_id, name=name,
            key_hash=hash_key(raw), prefix=raw[:10], rpm=rpm,
        )
        async with self.session() as s:
            s.add(key)
            await s.commit()
        return key, raw

    async def find_key(self, key_hash: str) -> tuple[ApiKey, Team] | None:
        async with self.session() as s:
            result = await s.execute(
                select(ApiKey, Team).join(Team, Team.id == ApiKey.team_id).where(ApiKey.key_hash == key_hash)
            )
            row = result.first()
            return (row[0], row[1]) if row else None

    async def list_keys(self, team_id: str | None = None) -> list[ApiKey]:
        async with self.session() as s:
            query = select(ApiKey).order_by(ApiKey.created_at)
            if team_id:
                query = query.where(ApiKey.team_id == team_id)
            return list((await s.execute(query)).scalars())

    async def revoke_key(self, key_id: str) -> bool:
        async with self.session() as s:
            result = await s.execute(
                update(ApiKey)
                .where(ApiKey.id == key_id, ApiKey.revoked_at.is_(None))
                .values(revoked_at=datetime.now(timezone.utc))
            )
            await s.commit()
            return result.rowcount > 0

    # -- usage ---------------------------------------------------------------
    async def insert_usage(self, rows: list[dict[str, Any]]) -> None:
        if not rows:
            return
        async with self.session() as s:
            s.add_all([UsageRecord(**row) for row in rows])
            await s.commit()

    async def spend_since(self, team_id: str, since: datetime) -> float:
        async with self.session() as s:
            result = await s.execute(
                select(func.coalesce(func.sum(UsageRecord.cost_usd), 0.0)).where(
                    UsageRecord.team_id == team_id, UsageRecord.ts >= since
                )
            )
            return float(result.scalar_one())

    async def usage_summary(self, since: datetime, team_id: str | None = None) -> list[dict[str, Any]]:
        async with self.session() as s:
            query = (
                select(
                    UsageRecord.team_id,
                    UsageRecord.provider,
                    UsageRecord.model,
                    UsageRecord.cache,
                    func.count().label("requests"),
                    func.sum(UsageRecord.prompt_tokens).label("prompt_tokens"),
                    func.sum(UsageRecord.completion_tokens).label("completion_tokens"),
                    func.sum(UsageRecord.cost_usd).label("cost_usd"),
                    func.avg(UsageRecord.latency_ms).label("avg_latency_ms"),
                )
                .where(UsageRecord.ts >= since)
                .group_by(UsageRecord.team_id, UsageRecord.provider, UsageRecord.model, UsageRecord.cache)
                .order_by(UsageRecord.team_id)
            )
            if team_id:
                query = query.where(UsageRecord.team_id == team_id)
            rows = (await s.execute(query)).all()
            return [
                {
                    "team_id": r.team_id, "provider": r.provider, "model": r.model, "cache": r.cache,
                    "requests": r.requests, "prompt_tokens": int(r.prompt_tokens or 0),
                    "completion_tokens": int(r.completion_tokens or 0),
                    "cost_usd": round(float(r.cost_usd or 0), 8),
                    "avg_latency_ms": round(float(r.avg_latency_ms or 0), 2),
                }
                for r in rows
            ]
