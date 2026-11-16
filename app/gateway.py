"""The Gateway: wires every component together and implements the request pipeline.

Request flow for POST /v1/chat/completions:

    auth -> validate -> resolve route -> rate limit -> budget check
         -> cache lookup (exact, then verified semantic) --hit--> respond
         -> failover executor -> provider adapter -> upstream
         -> account usage/cost -> cache store -> respond
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Coroutine

from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse

from .auth import AuthContext, Authenticator
from .cache.embedder import HashEmbedder, ProviderEmbedder
from .cache.manager import CachedResponse, CacheManager, CachePlan, LookupResult
from .config import GatewayConfig
from .core.failover import FailoverExecutor
from .core.router import LatencyTracker, ResolvedRoute, Router, Target
from .cost import Pricing, estimate_prompt_tokens, estimate_tokens
from .errors import GatewayError
from .limits.budget import SpendTracker
from .limits.ratelimit import Bucket, MemoryRateLimiter, RateDecision, RedisRateLimiter
from .observability import metrics
from .observability.tracing import context_from_headers, span
from .providers.base import ProviderError, StreamChunk, Usage
from .providers.registry import ProviderRegistry
from .schemas import (
    ChatCompletionRequest,
    EmbeddingRequest,
    build_chunk,
    build_completion,
    content_text,
    new_completion_id,
    usage_dict,
)
from .settings import Settings
from .storage.db import Database
from .storage.kv import KV, MemoryKV, RedisKV
from .storage.usage_writer import UsageWriter

logger = logging.getLogger("gateway")

_SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"}


def _sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, separators=(',', ':'))}\n\n"


class Gateway:
    def __init__(self, settings: Settings, config: GatewayConfig) -> None:
        self.settings = settings
        self.config = config
        self.db = Database(settings.database_url)
        self.registry = ProviderRegistry(config, settings)
        self.pricing = Pricing(config)
        self.latency = LatencyTracker()
        self.router = Router(config, self.registry, self.pricing, self.latency)
        self.executor = FailoverExecutor(self.registry, settings, self.latency)

        self.kv: KV
        if settings.redis_url:
            redis_kv = RedisKV(settings.redis_url)
            self.kv = redis_kv
            self.limiter: MemoryRateLimiter | RedisRateLimiter = RedisRateLimiter(redis_kv.client)
        else:
            self.kv = MemoryKV()
            self.limiter = MemoryRateLimiter()

        self.auth = Authenticator(self.db, ttl=settings.auth_cache_ttl_seconds)
        self.spend = SpendTracker(self.kv, self.db)
        self.usage = UsageWriter(
            self.db,
            flush_interval=settings.usage_flush_interval_seconds,
            max_queue=settings.usage_queue_size,
        )

        embedder = None
        if settings.semantic_cache_enabled:
            if settings.semantic_embedder == "provider":
                embedder = ProviderEmbedder(self.internal_embed, settings.semantic_embedding_model)
            else:
                embedder = HashEmbedder()
        self.cache = CacheManager(settings, self.kv, embedder, judge_fn=self.internal_chat)
        self._tasks: set[asyncio.Task[Any]] = set()

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        await self.db.init()
        await self._bootstrap()
        self.usage.start()
        if self.settings.redis_url and not await self.kv.ping():
            logger.warning("Redis at %s is not reachable; rate limiting fails open", self.settings.redis_url)
        if self.settings.using_default_credentials:
            logger.warning("Using default development credentials. Set GATEWAY_ADMIN_KEY and GATEWAY_BOOTSTRAP_KEY.")
        logger.info(
            "gateway started: state=%s cache=%s semantic=%s routes=%s",
            self.kv.backend, self.settings.cache_enabled, self.settings.semantic_cache_enabled,
            ", ".join(self.router.available_routes()) or "(none)",
        )

    async def stop(self) -> None:
        await self.drain()
        await self.usage.stop()
        await self.registry.aclose()
        await self.kv.close()
        await self.db.close()

    async def drain(self) -> None:
        """Wait for background work (stream finalisation) to finish."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    def _spawn(self, coro: Coroutine[Any, Any, Any]) -> None:
        # Keep a strong reference: the event loop only holds weak refs to tasks.
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _bootstrap(self) -> None:
        if not self.settings.bootstrap_key:
            return
        team = await self.db.get_team(self.settings.bootstrap_team)
        if team is None:
            team = await self.db.create_team(self.settings.bootstrap_team)
        from .storage.db import hash_key

        if await self.db.find_key(hash_key(self.settings.bootstrap_key)) is None:
            await self.db.create_key(team.id, "bootstrap", raw_key=self.settings.bootstrap_key)
            logger.info("created bootstrap API key for team '%s'", team.name)

    # ------------------------------------------------------------------ admission
    async def admit(self, auth: AuthContext) -> RateDecision:
        """Rate limit, then budget. Raises GatewayError if the request may not proceed."""
        buckets: list[Bucket] = []
        # The {team_id} hash tag keeps a team's buckets in one Redis Cluster slot,
        # which a multi-key Lua script requires.
        if auth.key_rpm:
            buckets.append(Bucket(f"gw:rl:{{{auth.team_id}}}:key:{auth.key_id}", auth.key_rpm, auth.key_rpm / 60))
        rpm = auth.team_rpm if auth.team_rpm is not None else self.settings.default_team_rpm
        if rpm and rpm > 0:
            buckets.append(Bucket(f"gw:rl:{{{auth.team_id}}}:team", auth.team_burst or rpm, rpm / 60))

        decision = await self.limiter.acquire(buckets)
        if not decision.allowed:
            metrics.RATE_LIMITED.labels(auth.team_name).inc()
            retry_after = max(1, math.ceil(decision.retry_after))
            raise GatewayError(
                429, f"Rate limit exceeded for team '{auth.team_name}'. Retry in {retry_after}s.",
                type="rate_limit_error", code="rate_limit_exceeded",
                headers={"Retry-After": str(retry_after), "x-ratelimit-remaining-requests": "0"},
            )

        if auth.monthly_budget_usd is not None:
            spent = await self.spend.get(auth.team_id)
            if spent >= auth.monthly_budget_usd:
                metrics.BUDGET_REJECTED.labels(auth.team_name).inc()
                # 402, not 429: SDKs auto-retry 429s, and retrying cannot fix an empty budget.
                raise GatewayError(
                    402,
                    f"Team '{auth.team_name}' has used its monthly budget "
                    f"(${spent:.6f} spent, budget ${auth.monthly_budget_usd:g}).",
                    type="insufficient_quota", code="budget_exceeded",
                )
        return decision

    # ------------------------------------------------------------------ accounting
    def _record(
        self,
        *,
        request_id: str,
        auth: AuthContext,
        route: str,
        kind: str = "chat",
        provider: str = "",
        model: str = "",
        stream: bool = False,
        status: str = "ok",
        error_code: str | None = None,
        usage: Usage | None = None,
        cost: float = 0.0,
        started: float,
        ttfb_ms: float | None = None,
        cache: str = "miss",
        attempts: int = 1,
    ) -> None:
        elapsed = time.perf_counter() - started
        usage = usage or Usage()
        self.usage.record(
            {
                "request_id": request_id, "ts": datetime.now(timezone.utc),
                "team_id": auth.team_id, "key_id": auth.key_id, "route": route, "kind": kind,
                "provider": provider, "model": model, "stream": stream, "status": status,
                "error_code": error_code, "prompt_tokens": usage.prompt_tokens,
                "completion_tokens": usage.completion_tokens, "usage_estimated": usage.estimated,
                "cost_usd": cost, "latency_ms": round(elapsed * 1000, 2), "ttfb_ms": ttfb_ms,
                "cache": cache, "attempts": attempts,
            }
        )
        stream_label = "true" if stream else "false"
        metrics.REQUESTS.labels(route, status if status == "ok" else (error_code or status), cache, stream_label).inc()
        metrics.REQUEST_DURATION.labels(route, stream_label, cache).observe(elapsed)
        if provider and cache in ("miss", "bypass"):
            metrics.TOKENS.labels(auth.team_name, provider, model, "prompt").inc(usage.prompt_tokens)
            metrics.TOKENS.labels(auth.team_name, provider, model, "completion").inc(usage.completion_tokens)
        if cost > 0:
            metrics.COST.labels(auth.team_name, provider or "gateway", model or "-").inc(cost)

    # ------------------------------------------------------------------ chat
    async def chat(self, body: ChatCompletionRequest, auth: AuthContext, request: Request) -> Response:
        route_label = "unknown"
        try:
            # If the caller sent a W3C `traceparent` header, join their trace.
            parent = context_from_headers(dict(request.headers))
            with span("gateway.chat", parent=parent, team=auth.team_name, model=body.model, stream=body.stream):
                if body.n not in (None, 1):
                    raise GatewayError(
                        400, "Only n=1 is supported.", type="invalid_request_error",
                        code="unsupported_parameter", param="n",
                    )
                route = self.router.resolve(body.model, kind="chat", needs_tools=bool(body.tools))
                route_label = route.name if route.name in self.config.models else "direct"
                return await self._chat(body, auth, request, route, route_label)
        except GatewayError as exc:
            if not getattr(exc, "recorded", False):
                metrics.REQUESTS.labels(
                    route_label, exc.code or str(exc.status_code), "none", "true" if body.stream else "false"
                ).inc()
            raise

    async def _chat(
        self, body: ChatCompletionRequest, auth: AuthContext, request: Request,
        route: ResolvedRoute, route_label: str,
    ) -> Response:
        started = time.perf_counter()
        request_id: str = request.state.request_id
        decision = await self.admit(auth)

        plan = self.cache.plan(body, route.name, auth.team_id, request.headers)
        lookup = await self.cache.lookup(plan)
        headers = {"x-gateway-request-id": request_id}
        if math.isfinite(decision.remaining):
            headers["x-ratelimit-remaining-requests"] = str(max(0, int(decision.remaining)))

        common = dict(request_id=request_id, auth=auth, route=route_label, stream=body.stream, started=started)

        if lookup.hit is not None:
            return await self._serve_cached(body, lookup, headers, common)

        cache_label = "miss" if plan.enabled else "bypass"
        headers["x-gateway-cache"] = cache_label
        try:
            if body.stream:
                return await self._serve_stream(body, route, plan, lookup, headers, common, cache_label)
            result, target, attempts = await self.executor.chat(route, body)
        except GatewayError as exc:
            if lookup.overhead_cost_usd:
                await self.spend.add(auth.team_id, lookup.overhead_cost_usd)
            self._record(
                **common, status="error", error_code=exc.code, cost=lookup.overhead_cost_usd,
                cache=cache_label, attempts=len(getattr(exc, "attempts", []) or []),
            )
            exc.recorded = True  # type: ignore[attr-defined]
            raise

        usage = result.usage or Usage(
            prompt_tokens=estimate_prompt_tokens(body),
            completion_tokens=estimate_tokens(content_text(result.message.get("content"))),
            estimated=True,
        )
        cost = self.pricing.cost(target.provider, target.model, usage.prompt_tokens, usage.completion_tokens)
        cost += lookup.overhead_cost_usd
        await self.spend.add(auth.team_id, cost)
        self._record(
            **common, provider=target.provider, model=target.model, usage=usage, cost=cost,
            cache=cache_label, attempts=len(attempts),
        )
        await self.cache.store(
            plan,
            CachedResponse(
                message=result.message, finish_reason=result.finish_reason,
                prompt_tokens=usage.prompt_tokens, completion_tokens=usage.completion_tokens,
                provider=target.provider, model=target.model,
            ),
        )
        headers.update(self._target_headers(target, len(attempts)))
        return JSONResponse(
            build_completion(
                completion_id=new_completion_id(), model=body.model, message=result.message,
                finish_reason=result.finish_reason, prompt_tokens=usage.prompt_tokens,
                completion_tokens=usage.completion_tokens,
            ),
            headers=headers,
        )

    @staticmethod
    def _target_headers(target: Target, attempts: int) -> dict[str, str]:
        return {
            "x-gateway-provider": target.provider,
            "x-gateway-model": target.model,
            "x-gateway-attempts": str(attempts),
        }

    # ------------------------------------------------------------------ cached responses
    async def _serve_cached(
        self, body: ChatCompletionRequest, lookup: LookupResult, headers: dict[str, str], common: dict[str, Any]
    ) -> Response:
        hit = lookup.hit
        assert hit is not None and lookup.layer is not None
        auth: AuthContext = common["auth"]
        if lookup.overhead_cost_usd:
            await self.spend.add(auth.team_id, lookup.overhead_cost_usd)
        # The row keeps the original token counts ("tokens saved"); cost is only
        # what verification itself cost.
        self._record(
            **common, provider=hit.provider, model=hit.model,
            usage=Usage(hit.prompt_tokens, hit.completion_tokens),
            cost=lookup.overhead_cost_usd, cache=lookup.layer, attempts=0,
        )
        headers.update(
            {
                "x-gateway-cache": lookup.layer,
                "x-gateway-provider": hit.provider,
                "x-gateway-model": hit.model,
                "x-gateway-attempts": "0",
            }
        )
        if lookup.similarity is not None:
            headers["x-gateway-similarity"] = f"{lookup.similarity:.4f}"

        completion_id = new_completion_id()
        if not body.stream:
            return JSONResponse(
                build_completion(
                    completion_id=completion_id, model=body.model, message=hit.message,
                    finish_reason=hit.finish_reason, prompt_tokens=hit.prompt_tokens,
                    completion_tokens=hit.completion_tokens,
                ),
                headers=headers,
            )

        include_usage = bool((body.stream_options or {}).get("include_usage"))

        async def replay() -> AsyncIterator[str]:
            created = int(time.time())
            mk = lambda **kw: _sse(build_chunk(completion_id=completion_id, created=created, model=body.model, **kw))  # noqa: E731
            tool_calls = hit.message.get("tool_calls")
            if tool_calls:
                indexed = [{**call, "index": i} for i, call in enumerate(tool_calls)]
                yield mk(delta={"role": "assistant", "content": None, "tool_calls": indexed})
            else:
                text = content_text(hit.message.get("content"))
                yield mk(delta={"role": "assistant", "content": ""})
                for i in range(0, len(text), 64):
                    yield mk(delta={"content": text[i : i + 64]})
            yield mk(delta={}, finish_reason=hit.finish_reason)
            if include_usage:
                yield mk(usage=usage_dict(hit.prompt_tokens, hit.completion_tokens))
            yield "data: [DONE]\n\n"

        return StreamingResponse(replay(), media_type="text/event-stream", headers={**headers, **_SSE_HEADERS})

    # ------------------------------------------------------------------ streaming
    async def _serve_stream(
        self, body: ChatCompletionRequest, route: ResolvedRoute, plan: CachePlan, lookup: LookupResult,
        headers: dict[str, str], common: dict[str, Any], cache_label: str,
    ) -> Response:
        # Failover happens in here, before any byte is sent to the client.
        first, upstream, target, attempts = await self.executor.open_stream(route, body)
        started: float = common["started"]
        ttfb_ms = round((time.perf_counter() - started) * 1000, 2)
        metrics.TTFB.labels(common["route"]).observe(ttfb_ms / 1000)

        completion_id = new_completion_id()
        created = int(time.time())
        include_usage = bool((body.stream_options or {}).get("include_usage"))
        state: dict[str, Any] = {
            "text": [], "usage": None, "finish": None, "tool_calls": False, "status": "ok", "error_code": None,
        }

        def chunk_sse(**kw: Any) -> str:
            return _sse(build_chunk(completion_id=completion_id, created=created, model=body.model, **kw))

        async def events() -> AsyncIterator[str]:
            role_sent = False
            chunk: StreamChunk | None = first
            try:
                while chunk is not None:
                    if chunk.usage is not None:
                        state["usage"] = chunk.usage
                    if chunk.delta or chunk.finish_reason:
                        delta = dict(chunk.delta)
                        if not role_sent:
                            delta.setdefault("role", "assistant")
                            role_sent = True
                        if isinstance(delta.get("content"), str):
                            state["text"].append(delta["content"])
                        if delta.get("tool_calls"):
                            state["tool_calls"] = True
                        if chunk.finish_reason:
                            state["finish"] = chunk.finish_reason
                        yield chunk_sse(delta=delta, finish_reason=chunk.finish_reason)
                    try:
                        chunk = await upstream.__anext__()
                    except StopAsyncIteration:
                        chunk = None
                if state["finish"] is None:  # upstream ended without a finish chunk
                    state["finish"] = "stop"
                    yield chunk_sse(delta={}, finish_reason="stop")
                if include_usage:
                    usage = self._stream_usage(body, state)
                    yield chunk_sse(usage=usage_dict(usage.prompt_tokens, usage.completion_tokens))
                yield "data: [DONE]\n\n"
            except ProviderError as exc:
                # Bytes are already on the wire: failing over now would mean
                # sending a second, different answer. Report and stop instead.
                state["status"], state["error_code"] = "error", "stream_interrupted"
                self.executor.breaker(target.provider).record_failure()
                logger.warning("stream from %s interrupted: %s", target.provider, exc.message)
                yield _sse(
                    {"error": {"message": f"Upstream stream interrupted: {exc.message}",
                               "type": "upstream_error", "param": None, "code": "stream_interrupted"}}
                )
            except (asyncio.CancelledError, GeneratorExit):
                state["status"], state["error_code"] = "error", "client_closed"
                raise
            finally:
                # Runs on completion, upstream error and client disconnect alike.
                # Spawned as a task so it still completes if we are being cancelled.
                self._spawn(self._finish_stream(upstream, body, target, plan, lookup, state, common, cache_label, len(attempts), ttfb_ms))

        headers.update(self._target_headers(target, len(attempts)))
        return StreamingResponse(events(), media_type="text/event-stream", headers={**headers, **_SSE_HEADERS})

    @staticmethod
    def _stream_usage(body: ChatCompletionRequest, state: dict[str, Any]) -> Usage:
        if state["usage"] is not None:
            return state["usage"]
        return Usage(
            prompt_tokens=estimate_prompt_tokens(body),
            completion_tokens=estimate_tokens("".join(state["text"])),
            estimated=True,
        )

    async def _finish_stream(
        self, upstream: Any, body: ChatCompletionRequest, target: Target, plan: CachePlan,
        lookup: LookupResult, state: dict[str, Any], common: dict[str, Any], cache_label: str,
        attempts: int, ttfb_ms: float,
    ) -> None:
        try:
            await upstream.aclose()  # releases the upstream connection
        except Exception:  # noqa: BLE001
            pass
        auth: AuthContext = common["auth"]
        usage = self._stream_usage(body, state)
        # A cut-off stream still consumed tokens upstream, so it is still billed.
        cost = self.pricing.cost(target.provider, target.model, usage.prompt_tokens, usage.completion_tokens)
        cost += lookup.overhead_cost_usd
        await self.spend.add(auth.team_id, cost)
        self._record(
            **common, provider=target.provider, model=target.model, status=state["status"],
            error_code=state["error_code"], usage=usage, cost=cost, ttfb_ms=ttfb_ms,
            cache=cache_label, attempts=attempts,
        )
        if state["status"] == "ok" and not state["tool_calls"]:
            await self.cache.store(
                plan,
                CachedResponse(
                    message={"role": "assistant", "content": "".join(state["text"])},
                    finish_reason=state["finish"] or "stop",
                    prompt_tokens=usage.prompt_tokens, completion_tokens=usage.completion_tokens,
                    provider=target.provider, model=target.model,
                ),
            )

    # ------------------------------------------------------------------ embeddings
    async def embeddings(self, body: EmbeddingRequest, auth: AuthContext, request: Request) -> Response:
        started = time.perf_counter()
        inputs = [body.input] if isinstance(body.input, str) else list(body.input)
        if not inputs or any(not isinstance(i, str) or not i for i in inputs):
            raise GatewayError(
                400, "'input' must be a non-empty string or list of non-empty strings.",
                type="invalid_request_error", code="invalid_input", param="input",
            )
        route = self.router.resolve(body.model, kind="embedding")
        route_label = route.name if route.name in self.config.models else "direct"
        await self.admit(auth)
        common = dict(request_id=request.state.request_id, auth=auth, route=route_label, kind="embedding", started=started)
        try:
            result, target, attempts = await self.executor.embed(route, inputs)
        except GatewayError as exc:
            self._record(**common, status="error", error_code=exc.code, cache="bypass")
            raise
        cost = self.pricing.cost(target.provider, target.model, result.prompt_tokens, 0)
        await self.spend.add(auth.team_id, cost)
        self._record(
            **common, provider=target.provider, model=target.model,
            usage=Usage(prompt_tokens=result.prompt_tokens), cost=cost, cache="bypass", attempts=len(attempts),
        )
        return JSONResponse(
            {
                "object": "list",
                "data": [{"object": "embedding", "index": i, "embedding": v} for i, v in enumerate(result.vectors)],
                "model": body.model,
                "usage": {"prompt_tokens": result.prompt_tokens, "total_tokens": result.prompt_tokens},
            },
            headers=self._target_headers(target, len(attempts)),
        )

    # ------------------------------------------------------------------ internal calls
    async def internal_chat(self, model: str, messages: list[dict[str, str]], max_tokens: int) -> tuple[str, float]:
        """A model call made by the gateway itself (the semantic-cache judge).

        Goes through routing + failover, but not through auth, limits or cache.
        """
        req = ChatCompletionRequest(model=model, messages=messages, temperature=0, max_tokens=max_tokens)  # type: ignore[arg-type]
        route = self.router.resolve(model, kind="chat")
        result, target, _ = await self.executor.chat(route, req)
        usage = result.usage or Usage()
        cost = self.pricing.cost(target.provider, target.model, usage.prompt_tokens, usage.completion_tokens)
        return content_text(result.message.get("content")), cost

    async def internal_embed(self, model: str, inputs: list[str]) -> list[list[float]]:
        route = self.router.resolve(model, kind="embedding")
        result, _, _ = await self.executor.embed(route, inputs)
        return result.vectors
