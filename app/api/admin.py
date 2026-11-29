"""Admin API: teams, keys, usage, provider health and fault injection.

Protected by GATEWAY_ADMIN_KEY (Authorization: Bearer <admin key>).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..errors import GatewayError
from ..gateway import Gateway
from ..providers.mock import FAULT_MODES, FaultProvider
from ..storage.db import month_start
from ..storage.models import ApiKey, Team
from .deps import admin_key_scheme, get_gateway, require_admin

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(admin_key_scheme), Depends(require_admin)])


class TeamCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    monthly_budget_usd: float | None = Field(default=None, ge=0)
    rpm: int | None = Field(default=None, ge=0)
    burst: int | None = Field(default=None, ge=1)


class TeamUpdate(BaseModel):
    monthly_budget_usd: float | None = Field(default=None, ge=0)
    rpm: int | None = Field(default=None, ge=0)
    burst: int | None = Field(default=None, ge=1)


class KeyCreate(BaseModel):
    team: str                       # team id or name
    name: str = Field(default="default", max_length=100)
    rpm: int | None = Field(default=None, ge=1)


class FaultUpdate(BaseModel):
    mode: str
    fail_rate: float | None = Field(default=None, ge=0, le=1)
    status: int | None = Field(default=None, ge=400, le=599)
    extra_latency_ms: float | None = Field(default=None, ge=0)
    fail_after_chunks: int | None = Field(default=None, ge=0)


def _team_json(team: Team, spend: float | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": team.id, "name": team.name, "monthly_budget_usd": team.monthly_budget_usd,
        "rpm": team.rpm, "burst": team.burst, "created_at": team.created_at.isoformat(),
    }
    if spend is not None:
        data["spend_this_month_usd"] = round(spend, 8)
    return data


def _key_json(key: ApiKey) -> dict[str, Any]:
    return {
        "id": key.id, "team_id": key.team_id, "name": key.name, "prefix": key.prefix + "...",
        "rpm": key.rpm, "created_at": key.created_at.isoformat(),
        "revoked_at": key.revoked_at.isoformat() if key.revoked_at else None,
    }


async def _team_or_404(gw: Gateway, ref: str) -> Team:
    team = await gw.db.get_team(ref)
    if team is None:
        raise GatewayError(404, f"Team '{ref}' not found.", type="invalid_request_error", code="team_not_found")
    return team


# ---------------------------------------------------------------- teams
@router.post("/teams", status_code=201)
async def create_team(body: TeamCreate, gw: Gateway = Depends(get_gateway)) -> dict[str, Any]:
    if await gw.db.get_team(body.name) is not None:
        raise GatewayError(409, f"Team '{body.name}' already exists.", type="invalid_request_error", code="team_exists")
    team = await gw.db.create_team(body.name, body.monthly_budget_usd, body.rpm, body.burst)
    return _team_json(team)


@router.get("/teams")
async def list_teams(gw: Gateway = Depends(get_gateway)) -> dict[str, Any]:
    teams = await gw.db.list_teams()
    return {"data": [_team_json(t, await gw.spend.get(t.id)) for t in teams]}


@router.patch("/teams/{team}")
async def update_team(team: str, body: TeamUpdate, gw: Gateway = Depends(get_gateway)) -> dict[str, Any]:
    """Only the fields present in the body change; send null to clear a limit."""
    existing = await _team_or_404(gw, team)
    values = body.model_dump(exclude_unset=True)
    updated = await gw.db.update_team(existing.id, values) if values else existing
    gw.auth.invalidate()  # limits are cached with the key: apply immediately
    assert updated is not None
    return _team_json(updated, await gw.spend.get(existing.id))


# ---------------------------------------------------------------- keys
@router.post("/keys", status_code=201)
async def create_key(body: KeyCreate, gw: Gateway = Depends(get_gateway)) -> dict[str, Any]:
    team = await _team_or_404(gw, body.team)
    key, secret = await gw.db.create_key(team.id, body.name, body.rpm)
    # The only time the secret is ever returned: we store just its hash.
    return {**_key_json(key), "key": secret}


@router.get("/keys")
async def list_keys(team: str | None = None, gw: Gateway = Depends(get_gateway)) -> dict[str, Any]:
    team_id = (await _team_or_404(gw, team)).id if team else None
    return {"data": [_key_json(k) for k in await gw.db.list_keys(team_id)]}


@router.delete("/keys/{key_id}")
async def revoke_key(key_id: str, gw: Gateway = Depends(get_gateway)) -> dict[str, Any]:
    if not await gw.db.revoke_key(key_id):
        raise GatewayError(404, f"Key '{key_id}' not found or already revoked.", type="invalid_request_error", code="key_not_found")
    gw.auth.invalidate()
    return {"id": key_id, "revoked": True}


# ---------------------------------------------------------------- usage
@router.get("/usage")
async def usage(team: str | None = None, days: int | None = None, gw: Gateway = Depends(get_gateway)) -> dict[str, Any]:
    """Aggregated usage. Default window: the current calendar month (UTC)."""
    await gw.usage.flush()
    since = datetime.now(timezone.utc) - timedelta(days=days) if days else month_start()
    team_id = (await _team_or_404(gw, team)).id if team else None
    rows = await gw.db.usage_summary(since, team_id)
    names = {t.id: t.name for t in await gw.db.list_teams()}
    for row in rows:
        row["team"] = names.get(row["team_id"], row["team_id"])
    return {
        "since": since.isoformat(),
        "total_cost_usd": round(sum(r["cost_usd"] for r in rows), 8),
        "total_requests": sum(r["requests"] for r in rows),
        "data": rows,
    }


# ---------------------------------------------------------------- routes
@router.get("/routes")
async def routes(gw: Gateway = Depends(get_gateway)) -> dict[str, Any]:
    """Every public model name with its targets in the order failover walks them.

    Enabled targets come first, ordered by the route's strategy exactly as a
    request would see them; disabled targets follow in config order.
    """
    data = []
    for name, route in gw.config.models.items():
        try:
            ordered = gw.router.resolve(name, kind=route.kind).targets
        except GatewayError:            # no enabled provider behind this route
            ordered = []
        seen = {(t.provider, t.model) for t in ordered}
        disabled = [t for t in route.targets if (t.provider, t.model) not in seen]
        targets = []
        for t in [*ordered, *disabled]:
            price = gw.pricing.price(t.provider, t.model)
            entry: dict[str, Any] = {
                "provider": t.provider, "model": t.model,
                "enabled": gw.registry.get(t.provider) is not None,
                "price_per_million": {"input": price.input, "output": price.output},
            }
            if entry["enabled"]:
                entry["circuit"] = gw.executor.breaker(t.provider).state.value
            targets.append(entry)
        data.append({
            "name": name, "kind": route.kind, "strategy": route.strategy,
            "available": bool(ordered), "targets": targets,
        })
    return {"data": data}


# ---------------------------------------------------------------- providers
@router.get("/providers")
async def providers(gw: Gateway = Depends(get_gateway)) -> dict[str, Any]:
    data = []
    for name in gw.registry.names():
        provider = gw.registry.get(name)
        breaker = gw.executor.breaker(name)
        entry: dict[str, Any] = {
            "name": name, "type": provider.type, "enabled": True,  # type: ignore[union-attr]
            "circuit": breaker.state.value, "consecutive_failures": breaker.consecutive_failures,
        }
        if isinstance(provider, FaultProvider):
            entry["fault"] = provider.describe_fault()
        data.append(entry)
    for name, reason in gw.registry.disabled.items():
        data.append({"name": name, "type": gw.config.providers[name].type, "enabled": False, "reason": reason})
    return {"data": data, "latency_ewma_seconds": gw.latency.snapshot()}


@router.put("/providers/{name}/fault")
async def set_fault(name: str, body: FaultUpdate, gw: Gateway = Depends(get_gateway)) -> dict[str, Any]:
    """Inject failures into a `type: fault` provider (demo and resilience tests)."""
    provider = gw.registry.get(name)
    if not isinstance(provider, FaultProvider):
        raise GatewayError(404, f"'{name}' is not a fault-injection provider.", type="invalid_request_error", code="not_a_fault_provider")
    if body.mode not in FAULT_MODES:
        raise GatewayError(400, f"mode must be one of {sorted(FAULT_MODES)}.", type="invalid_request_error", code="invalid_mode", param="mode")
    provider.set_fault(**body.model_dump())
    return {"name": name, "fault": provider.describe_fault()}


@router.post("/providers/{name}/breaker/reset")
async def reset_breaker(name: str, gw: Gateway = Depends(get_gateway)) -> dict[str, Any]:
    if gw.registry.get(name) is None:
        raise GatewayError(404, f"Provider '{name}' not found.", type="invalid_request_error", code="provider_not_found")
    gw.executor.breaker(name).reset()
    return {"name": name, "circuit": "closed"}


# ---------------------------------------------------------------- cache
@router.get("/cache")
async def cache_stats(gw: Gateway = Depends(get_gateway)) -> dict[str, Any]:
    s = gw.settings
    return {
        "enabled": s.cache_enabled, "ttl_seconds": s.cache_ttl_seconds, "scope": s.cache_scope,
        "semantic": {
            "enabled": s.semantic_cache_enabled,
            "embedder": gw.cache.embedder.name if gw.cache.embedder else None,
            "threshold": s.semantic_threshold,
            "judge_model": s.semantic_judge_model or None,
            **gw.cache.index.stats(),
        },
    }


@router.delete("/cache")
async def clear_cache(gw: Gateway = Depends(get_gateway)) -> dict[str, Any]:
    return await gw.cache.clear()
