# Operations

## Running the stack with Docker Compose

```bash
docker compose up --build        # add -d to run in the background
docker compose logs -f gateway
docker compose down              # add -v to also delete the data volumes
```

| Service | Image | Port | Role |
|---|---|---|---|
| `gateway` | built from `Dockerfile` | 8000 | the gateway, SQLite on a volume, Redis-backed state |
| `redis` | `redis:7-alpine` | internal | rate limits, spend counters, exact cache (append-only file on a volume) |
| `prometheus` | `prom/prometheus:v2.55.1` | 9090 | scrapes `gateway:8000/metrics` every 5 s |
| `grafana` | `grafana/grafana:11.3.0` | 3000 | provisioned data source and dashboard, anonymous access |
| `jaeger` | `jaegertracing/all-in-one:1.62.0` | 16686 | trace storage and UI, receives OTLP on 4318 |

Provider keys and overrides are read from your shell or from `.env` in the
project folder, which Compose loads automatically for `${VAR}` substitution.
Ollama runs on the host; see `GETTING_STARTED.md` stage 6.

The stack has not been started end to end yet (see the README). Image tags are
pinned to versions known to exist; newer ones can be substituted.

Anonymous admin access to Grafana and the default keys are for a local demo.
Remove `GF_AUTH_*` and set real keys anywhere else.

## Dashboard

"LLM Gateway" opens as Grafana's home dashboard. Rows:

1. Headline numbers: request rate, upstream failure rate, p95 latency, cache
   hit rate, spend, in-flight requests.
2. Latency percentiles (p50, p95, p99) and requests by outcome.
3. Upstream attempts by provider and outcome, circuit breaker state,
   failovers.
4. Upstream latency by provider, streaming time to first chunk.
5. Spend by team, tokens by provider, requests rejected by limits.
6. Cache lookups, semantic candidates refused by verification, judge calls.

The JSON is generated. To change a panel, edit
`observability/grafana/build_dashboard.py` and run it.

Prometheus counters reset when the gateway restarts. For durable cost figures
use `GET /admin/usage`, which reads the usage table.

## Metrics

| Metric | Type | Labels |
|---|---|---|
| `gateway_requests_total` | counter | `route`, `status`, `cache`, `stream` |
| `gateway_request_duration_seconds` | histogram | `route`, `stream`, `cache` |
| `gateway_stream_ttfb_seconds` | histogram | `route` |
| `gateway_inflight_requests` | gauge | |
| `gateway_provider_requests_total` | counter | `provider`, `model`, `outcome` |
| `gateway_provider_duration_seconds` | histogram | `provider` |
| `gateway_failovers_total` | counter | `route` |
| `gateway_circuit_state` | gauge | `provider` (0 closed, 1 half-open, 2 open) |
| `gateway_circuit_transitions_total` | counter | `provider`, `to` |
| `gateway_rate_limited_total` | counter | `team` |
| `gateway_budget_rejected_total` | counter | `team` |
| `gateway_limiter_errors_total` | counter | |
| `gateway_tokens_total` | counter | `team`, `provider`, `model`, `kind` |
| `gateway_cost_usd_total` | counter | `team`, `provider`, `model` |
| `gateway_cache_lookups_total` | counter | `layer`, `result` |
| `gateway_semantic_rejections_total` | counter | `stage` |
| `gateway_semantic_similarity` | histogram | |
| `gateway_semantic_judge_calls_total` | counter | `verdict` |
| `gateway_embedder_errors_total` | counter | |
| `gateway_usage_queue_depth` | gauge | |
| `gateway_usage_dropped_total` | counter | |

`status` on `gateway_requests_total` is `ok` or an error code
(`rate_limit_exceeded`, `budget_exceeded`, `upstream_error`, …). `route` is a
configured route name, `direct` for `provider/model` addressing, or `unknown`.

Queries worth knowing:

```promql
# p99 latency
histogram_quantile(0.99, sum by (le) (rate(gateway_request_duration_seconds_bucket[5m])))

# share of requests the gateway could not serve from any provider
sum(rate(gateway_requests_total{status=~"upstream_error|upstream_timeout|all_providers_unavailable|stream_interrupted"}[5m]))
  / sum(rate(gateway_requests_total[5m]))

# cache hit rate
sum(rate(gateway_requests_total{cache=~"exact|semantic"}[5m]))
  / sum(rate(gateway_requests_total{cache=~"exact|semantic|miss"}[5m]))

# spend per team over the last hour
sum by (team) (increase(gateway_cost_usd_total[1h]))
```

Alerts to start with: a breaker open for more than a few minutes
(`gateway_circuit_state == 2`), upstream failure rate above 1%,
`gateway_limiter_errors_total` increasing (Redis trouble),
`gateway_usage_dropped_total` increasing (usage log falling behind).

## Tracing

```
GATEWAY_OTEL_ENABLED=true
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
```

Any OTLP/HTTP collector works. Without Docker, a local Jaeger is enough:

```bash
docker run --rm -p 16686:16686 -p 4318:4318 -e COLLECTOR_OTLP_ENABLED=true jaegertracing/all-in-one:1.62.0
```

Each request produces a `gateway.chat` span with child spans for the cache
lookup, the judge call if any, and one span per provider attempt carrying its
outcome. A failed-over request shows the failed attempt and the successful one
side by side with their durations. If the caller sends a `traceparent` header,
the gateway's spans join the caller's trace.

## Logs

One line per event, each with the request id. `GATEWAY_LOG_JSON=true` emits
JSON for log aggregation. Per-request access logs are off for throughput; the
usage table and the metrics cover that need. Failed attempts, failovers and
breaker transitions are logged at `WARNING` or `INFO`.

## PostgreSQL

SQLite suits one instance. For more than one, or for durability beyond a
single disk:

```bash
pip install asyncpg
```

```
GATEWAY_DATABASE_URL=postgresql+asyncpg://gateway:secret@localhost:5432/gateway
```

Tables are created at startup. Nothing else changes: all queries go through
SQLAlchemy. This path is written to be portable but has not been run against
PostgreSQL yet; add `asyncpg` to `requirements.txt` when you adopt it. A
long-lived deployment should also add Alembic migrations.

## Running more than one instance

Requirements: `GATEWAY_REDIS_URL` set (shared limits, spend, exact cache) and a
shared database (PostgreSQL). Then run any number of gateway containers behind
a load balancer.

What stays per instance: circuit breakers, latency averages, the auth cache
(up to 30 s to see a revocation made on another instance) and the semantic
index (each instance warms its own).

Run one uvicorn worker per container. Multiple workers in one container would
need `prometheus_client` multiprocess mode.

## Deploying to a host

The container is a standard web service: one image, port 8000, configuration
through environment variables, `/health` for liveness and `/ready` for
readiness. Platforms such as Railway, Render or Fly.io can run it with a
managed Redis and PostgreSQL.

Before exposing it anywhere:

- [ ] Set a long random `GATEWAY_ADMIN_KEY`.
- [ ] Set `GATEWAY_BOOTSTRAP_KEY=` (empty) and create keys through the admin API.
- [ ] Remove the `mock` and `flaky` providers and their routes.
- [ ] Serve only over HTTPS (terminate TLS at the platform or a reverse proxy).
- [ ] Do not expose `/admin`, `/metrics`, `/ready` or `/docs` publicly.
- [ ] Give every team a budget. A public gateway with paid provider keys and no
      budget is an open wallet.
- [ ] Keep provider keys in the platform's secret store, never in the image or
      the repository.
- [ ] Ollama needs a GPU host, so a small cloud instance should route to cloud
      providers only.

## Backups and data

| Data | Where | If lost |
|---|---|---|
| Teams, keys, usage | database | keys must be reissued; history is gone. Back this up |
| Spend counters | Redis | rebuilt from the usage table on next use |
| Rate-limit buckets | Redis | reset to full |
| Cache | Redis and memory | rebuilt by traffic |

Prompts and responses are stored only in the cache (Redis and process memory)
for the TTL. The usage table holds metadata, not content. If cached content is
sensitive, shorten the TTL, disable the cache, or have clients send
`x-gateway-cache: bypass`.
