"""The browser console: a static single-page app served by the gateway itself.

It is same-origin on purpose. The gateway has no CORS middleware and the page
needs none: it calls /v1 with an API key and /admin with the admin key, exactly
like any other client, so it gets no privileges the HTTP API does not grant.
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from starlette.responses import FileResponse, RedirectResponse, Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
_INDEX = STATIC_DIR / "index.html"

router = APIRouter(tags=["ui"])


@router.get("/", include_in_schema=False)
async def root() -> RedirectResponse:
    return RedirectResponse("/playground")


@router.get("/playground", include_in_schema=False)
async def playground() -> FileResponse:
    # no-cache = revalidate every load (cheap 304s), so edits show up immediately.
    return FileResponse(_INDEX, media_type="text/html", headers={"Cache-Control": "no-cache"})


class StaticAssets(StaticFiles):
    """StaticFiles that makes browsers revalidate, so a changed app.js is never stale."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response
