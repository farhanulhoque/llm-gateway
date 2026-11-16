# Architecture

## The idea in one paragraph

The gateway is a reverse proxy that speaks the OpenAI Chat Completions
protocol. Because every request passes through it, it is the one place that
can enforce who may call what, how often and for how much, decide which
provider serves a request, recover when a provider fails, avoid paying twice
for the same answer, and record what happened. The OpenAI request shape is
both the public contract and the internal canonical format. Each provider is
wrapped in an adapter that translates at the edge.

## Request flow

```
POST /v1/chat/completions
        │
        ▼
  RequestContextMiddleware     assign request id, count in-flight requests
        │
        ▼
  require_auth                 Bearer key ─▶ SHA-256 ─▶ cached lookup ─▶ AuthContext (team, limits, budget)
        │                      401 if missing or unknown
        ▼
  body validation              pydantic; 400 in the OpenAI error shape
        │
        ▼
  Gateway.chat
    ├─ Router.resolve          "model" ─▶ ordered list of (provider, model) targets      404 / 503
    ├─ admit                   token bucket (key + team), then budget check              429 / 402
    ├─ CacheManager.plan       is this request cacheable? compute keys
    ├─ CacheManager.lookup     exact ─▶ semantic (similarity ─▶ guard ─▶ judge)
    │      └─ hit ─────────────────────────────────────────────▶ respond, record, done
    ├─ FailoverExecutor        for each target: breaker.allow? ─▶ call with timeout ─▶ classify
    │      └─ provider adapter ─▶ upstream API
    ├─ accounting              usage ─▶ cost ─▶ spend counter, usage queue, metrics
    ├─ CacheManager.store      exact entry, plus semantic entry if eligible
    └─ respond                 OpenAI-shaped JSON, or SSE stream
```

Why this order:

- **Auth first.** Nothing else is safe to do for an unidentified caller.
- **Route before limits.** A typo in the model name should be a 404, not
  something that costs the caller a rate-limit token.
- **Limits before cache.** A cached answer still counts against the rate
  limit, and a team that is over budget is cut off, full stop. Limits are
  about the caller's entitlement, not about the gateway's costs.
- **Cache before routing work.** A hit never touches a provider or a breaker.
- **Accounting before the cache write and the response.** Spend is recorded as
  soon as cost is known, so the next admission check sees it.

## Components

| Component | File | Responsibility | State |
|---|---|---|---|
| `Gateway` | `app/gateway.py` | Owns all components; implements the pipeline | none of its own |
| `Authenticator` | `app/auth.py` | Key hash lookup with a short-TTL cache | in-process cache |
| `Router` | `app/core/router.py` | Model name → ordered targets | latency EWMA (in-process) |
| `FailoverExecutor` | `app/core/failover.py` | Walk targets, timeouts, classify outcomes | circuit breakers (in-process) |
| `CircuitBreaker` | `app/core/breaker.py` | closed / open / half-open state machine | in-process |
| `Provider` adapters | `app/providers/` | Translate to and from one upstream API | pooled HTTP client |
| Rate limiter | `app/limits/ratelimit.py` | Token bucket, atomic multi-bucket check | Redis or memory |
| `SpendTracker` | `app/limits/budget.py` | Month-to-date spend per team | Redis or memory, seeded from DB |
| `CacheManager` | `app/cache/manager.py` | Exact and semantic lookup, verification, store | exact: Redis or memory. semantic index: in-process |
| `UsageWriter` | `app/storage/usage_writer.py` | Batched, asynchronous usage log | queue → database |
| `Database` | `app/storage/db.py` | Teams, keys, usage records | SQLite or PostgreSQL |

## Where state lives, and why

| State | Location | Reason |
|---|---|---|
| Teams, keys, usage records | Database | Durable, relational, queried by admins |
| Rate-limit buckets | Redis | Must be shared and atomic across instances; naturally expiring |
| Spend counters | Redis, seeded from the database | Checked on every request, so it must be fast; the database remains the source of truth |
| Exact cache | Redis | Shared across instances, TTL built in |
| Semantic index | Process memory | Simplest correct option; see the upgrade path in `SEMANTIC_CACHE.md` |
| Circuit breakers | Process memory | Deliberately local, see below |
| Auth cache | Process memory | Avoids a database read per request |

Without `GATEWAY_REDIS_URL`, the Redis-backed pieces fall back to in-process
implementations behind the same interfaces (`KV`, the limiter). That is what
makes `python -m app` work with no infrastructure. It is correct for exactly
one gateway process.

**Why breakers are local.** Each instance observes the provider through its own
connections and learns about an outage within a few requests. Sharing breaker
state through Redis would add a dependency to the one component whose job is to
keep working when dependencies fail, and a network partition between one
instance and the provider is a real, instance-specific condition.

## The provider abstraction

```python
class Provider:
    async def chat(self, model, req) -> ChatResult
    def stream(self, model, req) -> AsyncIterator[StreamChunk]
    async def embed(self, model, inputs) -> EmbedResult
```

`ChatResult` and `StreamChunk` carry OpenAI-shaped message and delta
dictionaries plus a normalised `Usage`. Everything above the adapters is
provider-agnostic, which is what makes targets interchangeable for failover.

What each adapter translates:

| | OpenAI-compatible | Anthropic | Ollama |
|---|---|---|---|
| Endpoint | `/chat/completions` | `/v1/messages` | `/api/chat` |
| System prompt | a message | top-level `system` field | a message |
| Sampling params | top level | top level, `temperature` clamped to 0–1 | nested under `options`, renamed |
| `max_tokens` | optional | mandatory (a default is supplied) | `options.num_predict` |
| Reply | `choices[0].message` | list of content blocks | `message.content` |
| Usage fields | `prompt_tokens` / `completion_tokens` | `input_tokens` / `output_tokens` | `prompt_eval_count` / `eval_count` |
| Streaming | SSE, uniform chunks, `[DONE]` | SSE, typed events | newline-delimited JSON |
| Stream usage | only with `stream_options.include_usage` | split across `message_start` and `message_delta` | in the final line |

Errors are normalised into `ProviderError` with two decisions already made:
`retryable` (could another provider succeed?) and `breaker_effect` (does this
say anything about the provider's health?).

| Upstream outcome | Retry elsewhere? | Breaker |
|---|---|---|
| Timeout, connection error | yes | failure |
| HTTP 5xx, 429 | yes | failure |
| HTTP 401, 403, 404 | yes (the problem is this provider's key or model) | failure |
| HTTP 400, 413, 422 | **no** (the request is bad everywhere) | success (the provider is healthy) |
| Adapter cannot express the request | yes | no effect |

## Failover and the streaming boundary

`FailoverExecutor._run` is one loop used by chat, streaming and embeddings:

```
for target in route.targets:
    if not breaker.allow():      record "circuit_open", continue
    run call under timeout
    success            → breaker.record_success(); return
    retryable failure  → breaker.record_failure(); continue
    request rejected   → raise UpstreamRejected (no further attempts)
raise AllProvidersFailed       → 502, 503 (all breakers open) or 504 (last attempt timed out)
```

A total deadline (`GATEWAY_TOTAL_DEADLINE_SECONDS`) bounds the whole walk so a
request cannot wait `N × timeout`.

Streaming changes one thing. HTTP status and headers go out with the first
byte, and tokens cannot be unsent. So failover is only possible before the
first chunk is forwarded:

```
open_stream:   target A ── first chunk times out ──▶ target B ── first chunk arrives ──▶ commit to B
                                                                                          │
events():      forward B's chunks ... B dies mid-stream ─▶ emit an SSE error event, stop, record failure
```

`open_stream` pulls the first chunk inside the failover loop. After it returns,
the response is committed. A mid-stream failure is reported in-band as an
`error` event; starting a second provider there would splice two different
answers together.

## Streaming lifecycle and accounting

The SSE generator in `Gateway._serve_stream` has three exits: normal
completion, upstream failure, and client disconnect. All three land in the same
`finally`, which spawns `_finish_stream` as a background task. That task closes
the upstream connection, records usage and cost (estimated from the text
forwarded so far if the provider never sent final usage), and writes the cache
entry only if the stream completed cleanly. It is a task, not inline code,
because a cancelled generator cannot reliably `await`.

## Data model

```
teams                      api_keys                        usage_records
─────                      ────────                        ─────────────
id                    ◀──  team_id                         request_id, ts
name (unique)              name                            team_id, key_id
monthly_budget_usd         key_hash (unique, SHA-256)      route, provider, model, kind, stream
rpm, burst                 prefix (display only)           status, error_code, attempts
created_at                 rpm (optional per-key limit)    prompt_tokens, completion_tokens, usage_estimated
                           created_at, revoked_at          cost_usd, latency_ms, ttfb_ms
                                                           cache (miss | exact | semantic | bypass)
```

One usage row per admitted request, successful or not. It is the audit trail,
the source for `/admin/usage`, and what spend counters are rebuilt from.

## Observability

Three signals, joined by the request id (`x-request-id`):

- **Logs** carry the request id on every line (`app/logging_setup.py`).
- **Metrics** are Prometheus counters and histograms (`app/observability/metrics.py`),
  with bounded label sets only.
- **Traces** are OpenTelemetry spans: `gateway.chat` → `cache.lookup`
  (→ `cache.judge`) → one `provider.chat` or `provider.stream` span per
  attempt. An incoming `traceparent` header is honoured, so the gateway's spans
  attach to the caller's trace.

## Concurrency model

One process, one event loop, `async` end to end. The workload is waiting on
upstream sockets, which is exactly what an event loop is good at. Code between
two `await`s runs without interleaving, which the in-memory limiter and the
breakers rely on instead of locks. Anything shared between processes goes
through Redis, where atomicity comes from a Lua script or single commands
(`INCRBYFLOAT`, `SET NX`).

Scale out by running more gateway processes behind a load balancer with Redis
configured. Do not use multiple uvicorn workers in one container without
switching `prometheus_client` to multiprocess mode.

## Extending it

| To add | Do |
|---|---|
| A provider that speaks the OpenAI protocol | Add a `type: openai` entry with its `base_url` in `gateway.yaml`. No code. |
| A provider with its own API | Subclass `HTTPProvider` (see `ollama.py`), register the type in `providers/registry.py` and `config.py` |
| A routing strategy | Add a branch in `Router._order` and the name in `RouteConfig.strategy` |
| A verification stage | Add it between the guard and the judge in `CacheManager._lookup` |
| A metric | Declare it in `observability/metrics.py`, add a panel in `build_dashboard.py` |
