"""Operational endpoints: liveness, readiness, Prometheus metrics."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text
from starlette.responses import JSONResponse, Response

from ..gateway import Gateway
from .deps import get_gateway

router = APIRouter(tags=["ops"])


@router.get("/health")
async def health() -> dict[str, str]:
    """Liveness: the process is up. Deliberately checks no dependency."""
    return {"status": "ok"}


@router.get("/ready")
async def ready(gw: Gateway = Depends(get_gateway)) -> Response:
    """Readiness: can this instance actually serve traffic right now?"""
    checks: dict[str, str] = {}
    try:
        async with gw.db.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as exc:  # noqa: BLE001
        checks["database"] = f"error: {exc}"
    checks["state_backend"] = gw.kv.backend
    checks["state"] = "ok" if await gw.kv.ping() else "error"
    checks["providers"] = ",".join(gw.registry.names()) or "none"
    ok = checks["database"] == "ok" and bool(gw.registry.names())
    # A Redis outage degrades (limits fail open) but does not make us unready.
    return JSONResponse({"status": "ready" if ok else "not_ready", "checks": checks}, status_code=200 if ok else 503)


@router.get("/metrics")
async def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
