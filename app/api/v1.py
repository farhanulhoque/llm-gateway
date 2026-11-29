"""OpenAI-compatible public API."""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, Request
from starlette.responses import Response

from ..auth import AuthContext
from ..gateway import Gateway
from ..schemas import ChatCompletionRequest, EmbeddingRequest
from .deps import api_key_scheme, get_gateway, require_auth

router = APIRouter(prefix="/v1", tags=["openai-compatible"], dependencies=[Depends(api_key_scheme)])


@router.post("/chat/completions")
async def chat_completions(
    body: ChatCompletionRequest,
    request: Request,
    auth: AuthContext = Depends(require_auth),
    gw: Gateway = Depends(get_gateway),
) -> Response:
    return await gw.chat(body, auth, request)


@router.post("/embeddings")
async def embeddings(
    body: EmbeddingRequest,
    request: Request,
    auth: AuthContext = Depends(require_auth),
    gw: Gateway = Depends(get_gateway),
) -> Response:
    return await gw.embeddings(body, auth, request)


@router.get("/models")
async def list_models(
    auth: AuthContext = Depends(require_auth), gw: Gateway = Depends(get_gateway)
) -> dict[str, object]:
    created = int(time.time())
    # "kind" is a gateway extension (OpenAI SDKs ignore unknown fields): it tells
    # a client which endpoint a name serves, chat or embeddings.
    return {
        "object": "list",
        "data": [
            {
                "id": name, "object": "model", "created": created, "owned_by": "llm-gateway",
                "kind": gw.config.models[name].kind,
            }
            for name in gw.router.available_routes()
        ],
    }
