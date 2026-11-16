# Design decisions, trade-offs and limitations

For each decision: what was chosen, what the alternative was, and why. The
limitations are listed as plainly as the features, because knowing where a
system stops is part of understanding it.

## Decisions

### Python and FastAPI, not Go

A gateway is I/O-bound: it waits on upstream sockets. An async runtime handles
that well in any language, and Python has first-class libraries for the parts
that matter here (HTTP, embeddings, numerics). Measured overhead is about
1.5 ms per request against upstream calls of hundreds of milliseconds.

The cost: roughly 0.6 ms of CPU per request on one core, so about 1,500
requests/s per process, and no parallelism within a process because of the
GIL. Go would give several times that per instance. For an LLM gateway the
bottleneck is provider latency and spend long before it is proxy CPU, and
scaling out is a matter of running more processes.

### The OpenAI shape is the canonical internal format

Clients already speak it, so the largest class of traffic passes through with
no translation and unknown fields survive. The alternative, a neutral internal
model, would mean translating every request twice and deciding what to do with
each field the model does not know about.

The cost: provider features with no OpenAI equivalent have nowhere to go, and
the internal model follows OpenAI's naming.

### Failover instead of same-provider retries

When a target fails, the next target is tried. The failed one is not retried.
Retrying a struggling provider adds load exactly when it is least able to
take it, and a different provider is more likely to succeed.

The cost: a route with a single target gets no second chance on a transient
error. For such routes a bounded retry with jittered backoff would help. Not
built.

### Which errors fail over

400, 413 and 422 are returned to the client: the request is wrong and will be
wrong everywhere. Everything else moves on, including 401, 403 and 404,
because a bad key or a missing model is that provider's problem.

The cost: some 400s are provider-specific (a context-length limit one model
has and another does not). Those are not failed over. Distinguishing them
would mean parsing each provider's error body.

### Circuit breaker counts consecutive failures

Simple to implement, test and explain. It opens after 5 failures in a row and
probes after 30 seconds.

The cost, measured in `LOAD_TESTING.md`: a provider that fails 20% of the time
trips it by chance under concurrency, and the provider is then abandoned for
30 seconds although it mostly works. The better rule is a failure *rate* over
a rolling window with a minimum volume (for example: at least 20 calls in the
last 10 seconds and more than half failed). The state machine and the call
sites would not change; only the trip condition.

### Breaker state is per process

Explained in `ARCHITECTURE.md`. The cost: with N instances, a dead provider
receives up to N × 5 failing calls before all of them have opened, and N
probes per cool-down instead of one.

### Streaming: commit at the first chunk

Failover is possible until the first chunk has been received from a provider,
never after. A mid-stream failure becomes an in-band error event.

The alternative, buffering the whole answer so a failure can be hidden,
destroys the point of streaming.

### Rate limiting: token bucket in a Redis Lua script

Chosen over a fixed-window counter (burst at window edges) and a sliding log
(memory per request). Lua makes the read-modify-write atomic across
instances. Buckets are checked all-or-nothing in one script.

The limit is on requests, not tokens. A team can stay under its request rate
while sending very large prompts. The budget bounds the damage, but a
tokens-per-minute bucket (cost known only after the call, so charged
afterwards) would be the proper control.

### Limiter fails open, budget fails over to the database

If Redis is down the limiter allows traffic, because turning a limiter outage
into a full outage is the worse failure. Budgets guard money, so on a Redis
error the spend is computed from the database instead.

The cost of failing open: no rate limiting during a Redis outage. Each
affected request may also wait up to the 2-second Redis timeout before failing
open; a breaker around the Redis client would remove that delay.

### Budget enforcement is check-then-record

A request is admitted if recorded spend is below the budget, and its cost is
added when it completes. Spend can overshoot by the cost of requests in flight
at the moment the budget is reached.

The stricter alternative reserves an estimated maximum cost at admission and
settles the difference afterwards. It needs an estimate of output tokens
before the call and careful handling of failures. Not built.

### 402 for an exhausted budget

OpenAI itself uses 429 with `insufficient_quota`. This gateway uses 402
because OpenAI SDKs retry 429 automatically and retrying cannot help. The cost
is a small deviation from OpenAI's behaviour that a client matching on status
codes would notice.

### API keys hashed with SHA-256

Fast, and safe for high-entropy random keys. See `CONCEPTS.md` §8.

### Usage log is asynchronous and batched

Keeps database writes off the request path. Rows still queued are lost on a
crash, and the queue drops records rather than block when full (counted in
`gateway_usage_dropped_total`). Spend counters are updated synchronously, so
budgets are unaffected.

With in-memory state there is one more gap: after a crash the spend counter is
rebuilt from the usage table, so cost from rows that were never flushed (up to
half a second of traffic) is forgotten. With Redis the counter survives.

### Money is stored as floating point

`cost_usd` is a float. Summing millions of floats accumulates rounding error.
A billing system would store integer micro-dollars or a decimal type. For
budget enforcement to the nearest cent it does not matter; for invoicing it
would.

### Two state backends behind one interface

In-memory implementations exist so the project runs with no infrastructure and
tests are fast. The cost is two code paths. The Redis path is covered by tests
against a real Redis, including a concurrency test for the Lua script.

### SQLite by default

Zero setup, and good enough for a usage log written by one batched writer. It
allows one writer at a time and lives on one machine's disk, so more than one
gateway instance needs PostgreSQL (`OPERATIONS.md`). Schema changes are applied
with `create_all`; there are no migrations, which a long-lived deployment
would need (Alembic).

### Semantic cache decisions

Covered in `SEMANTIC_CACHE.md`: similarity only nominates, full-context
namespaces, a guard that can only err toward not serving, a fail-closed judge
with bounded cost, and an in-process index.

### Cache scope defaults to the team

One team cannot read another team's cached answers, at the cost of a lower hit
rate for questions that several teams ask.

## Known limitations

Functional:

- **Tool calls and images** pass through only on OpenAI-type providers. The
  Anthropic and Ollama adapters handle text chat, and a request with `tools` is
  routed only to capable providers.
- **`n > 1`** is rejected.
- **Only chat completions and embeddings.** No Responses API, legacy
  completions, images or audio.
- **Token estimates** (used only when a provider reports no usage) assume four
  characters per token and are flagged in the usage record.
- **Anthropic prompt caching** tokens are not accounted separately.
- **Embedding failover** across different models would return incomparable
  vectors. Embedding routes should have one target, or identical models.

Operational:

- **One event loop per process.** Scale by adding processes behind a load
  balancer, with Redis and PostgreSQL.
- **No request coalescing.** Ten identical requests arriving together all miss
  the cache and all call the provider. A single-flight map keyed by the exact
  cache key would collapse them.
- **No admission control on concurrency.** There is a rate limit but no cap on
  in-flight requests per provider (a bulkhead), so a slow provider can
  accumulate open connections up to the pool limit.
- **Readiness does not check providers.** An instance reports ready even if
  every provider is unreachable.
- **Admin API has a single shared key** and no audit log.
- **Route configuration is read at startup.** Changing `gateway.yaml` requires
  a restart.
- **No hedged requests**, weighted routing or quality-based routing. "Cheapest
  model meeting a quality bar" needs an evaluation harness to define the bar,
  which is a separate project.

Verification gaps are listed in the README.

## What is being reinvented, and whether it is worth it

| Capability | Existing tools | Worth rebuilding here? |
|---|---|---|
| OpenAI-compatible proxy over many providers | LiteLLM, Portkey, OpenRouter, Cloudflare AI Gateway | As a product, no. As a way to understand and demonstrate every layer, yes. LiteLLM supports far more providers and edge cases than these three adapters. |
| Failover, retries | all of the above | Same. The interesting part is the classification rules and the streaming boundary, which you can now explain. |
| Rate limits, budgets, keys | LiteLLM proxy, Portkey | Same. |
| Metrics and tracing | all, plus dedicated tools such as Langfuse and Helicone | Standard instrumentation, correctly reused: Prometheus, Grafana and OpenTelemetry are not reimplemented. |
| Semantic cache | LiteLLM, Portkey, GPTCache | This is the part with a real difference: verification before serving, and a measured false-serve rate. |

Things deliberately not built: a vector database, a metrics system, a
dashboard UI, and a provider SDK for every vendor.

If you need a gateway for production work today, use LiteLLM or a hosted
gateway. The value of this project is that you can explain every line of it.

## Next steps, in order of value

1. Run against real providers and close the verification checklist.
2. Evaluate the semantic cache with a real embedder and judge on an
   independently written pair set, and publish the numbers.
3. Failure-rate circuit breaker.
4. Request coalescing (single flight).
5. Tokens-per-minute limits and budget reservation.
6. PostgreSQL with migrations; shared vector index (Redis vector search or pgvector).
7. Per-provider concurrency limits.
8. Online audit of semantic hits for a live false-serve estimate.
