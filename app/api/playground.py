"""Browser playground: one static page for trying the gateway by hand.

Served from the gateway itself rather than opened as a file, because the page
calls /v1/chat/completions with the same origin. The gateway has no CORS
middleware, so a page loaded from anywhere else could not reach it.

Like /docs, this is a development convenience: do not expose it publicly
(see the checklist in docs/OPERATIONS.md).
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from starlette.responses import FileResponse

router = APIRouter(tags=["playground"])

_PAGE = Path(__file__).resolve().parent.parent / "static" / "playground.html"


@router.get("/playground", include_in_schema=False)
async def playground() -> FileResponse:
    # no-store: the page is tiny and changes while you edit it.
    return FileResponse(_PAGE, media_type="text/html", headers={"Cache-Control": "no-store"})
