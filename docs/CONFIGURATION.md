# Configuration

Two sources:

- **Environment variables** (or `.env`): secrets, URLs and tunables that differ
  per environment. Defined in `app/settings.py`.
- **`config/gateway.yaml`**: providers, routes and pricing. Defined in
  `app/config.py`.

A real environment variable overrides the same name in `.env`. Changes to
either source need a restart.

## Environment variables

All gateway settings are prefixed `GATEWAY_`.

### Server

| Variable | Default | Meaning |
|---|---|---|
| `GATEWAY_HOST` | `0.0.0.0` | Bind address |
| `GATEWAY_PORT` | `8000` | Port |
| `GATEWAY_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `GATEWAY_LOG_JSON` | `false` | One JSON object per log line |
| `GATEWAY_CONFIG_PATH` | `config/gateway.yaml` | Topology file |

### State

| Variable | Default | Meaning |
|---|---|---|
| `GATEWAY_DATABASE_URL` | `sqlite+aiosqlite:///./gateway.db` | SQLAlchemy async URL. PostgreSQL: `postgresql+asyncpg://user:pass@host/db` |
| `GATEWAY_REDIS_URL` | empty | e.g. `redis://localhost:6379/0`. Empty means in-process state (single instance only) |

### Authentication

| Variable | Default | Meaning |
|---|---|---|
| `GATEWAY_ADMIN_KEY` | `admin-dev-local` | Key for `/admin/*`. **Change it.** |
| `GATEWAY_BOOTSTRAP_KEY` | `sk-gw-dev-local` | If set, this API key is created at startup. Set to empty in real deployments and create keys through the admin API |
| `GATEWAY_BOOTSTRAP_TEAM` | `default` | Team the bootstrap key belongs to |
| `GATEWAY_AUTH_CACHE_TTL_SECONDS` | `30` | How long key lookups are cached in memory |

### Timeouts

| Variable | Default | Meaning |
|---|---|---|
| `GATEWAY_CONNECT_TIMEOUT_SECONDS` | `5` | TCP/TLS connect to a provider |
| `GATEWAY_REQUEST_TIMEOUT_SECONDS` | `120` | One non-streaming attempt (override per provider with `timeout_seconds`) |
| `GATEWAY_STREAM_FIRST_CHUNK_TIMEOUT_SECONDS` | `30` | Wait for the first streamed chunk before failing over |
| `GATEWAY_STREAM_IDLE_TIMEOUT_SECONDS` | `60` | Maximum silence between chunks |
| `GATEWAY_TOTAL_DEADLINE_SECONDS` | `300` | All failover attempts for one request |

### Circuit breaker

| Variable | Default | Meaning |
|---|---|---|
| `GATEWAY_BREAKER_FAILURE_THRESHOLD` | `5` | Consecutive failures before opening |
| `GATEWAY_BREAKER_OPEN_SECONDS` | `30` | Cool-down before a probe |

### Rate limiting

| Variable | Default | Meaning |
|---|---|---|
| `GATEWAY_DEFAULT_TEAM_RPM` | `600` | Requests per minute for teams with no explicit limit. `0` disables the default |

Per-team `rpm` and `burst` and per-key `rpm` are set through the admin API.
`burst` is the bucket capacity and defaults to `rpm`.

### Cache

| Variable | Default | Meaning |
|---|---|---|
| `GATEWAY_CACHE_ENABLED` | `true` | Exact-match cache |
| `GATEWAY_CACHE_TTL_SECONDS` | `3600` | Entry lifetime, both layers |
| `GATEWAY_CACHE_SCOPE` | `team` | `team` isolates tenants. `global` shares entries across teams |
| `GATEWAY_CACHE_MAX_TEMPERATURE` | `2.0` | Requests that set a temperature above this are never cached. Requests that omit `temperature` are always cacheable |
| `GATEWAY_SEMANTIC_CACHE_ENABLED` | `false` | Semantic layer (`.env.example` turns it on) |
| `GATEWAY_SEMANTIC_EMBEDDER` | `hash` | `hash` (built in, lexical) or `provider` (an embedding route) |
| `GATEWAY_SEMANTIC_EMBEDDING_MODEL` | `embed` | Embedding route used when the embedder is `provider` |
| `GATEWAY_SEMANTIC_THRESHOLD` | `0.80` | Minimum cosine similarity to become a candidate. Embedder-specific: calibrate with `scripts/eval_semantic_cache.py` |
| `GATEWAY_SEMANTIC_TOP_K` | `3` | Candidates examined per lookup |
| `GATEWAY_SEMANTIC_JUDGE_MODEL` | empty | Chat route used as judge. Empty means guard only |
| `GATEWAY_SEMANTIC_MAX_CHARS` | `2000` | Longer final messages skip the semantic layer |
| `GATEWAY_SEMANTIC_MAX_ENTRIES_PER_NAMESPACE` | `2000` | Oldest entries are overwritten beyond this |
| `GATEWAY_SEMANTIC_MAX_NAMESPACES` | `5000` | Least recently used namespaces are dropped beyond this |

### Usage log

| Variable | Default | Meaning |
|---|---|---|
| `GATEWAY_USAGE_FLUSH_INTERVAL_SECONDS` | `0.5` | Batch write interval |
| `GATEWAY_USAGE_QUEUE_SIZE` | `10000` | Records are dropped (and counted) beyond this |

### Tracing

| Variable | Default | Meaning |
|---|---|---|
| `GATEWAY_OTEL_ENABLED` | `false` | Export spans over OTLP/HTTP |
| `GATEWAY_OTEL_SERVICE_NAME` | `llm-gateway` | Service name on spans |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | (OTel default) | Collector, e.g. `http://localhost:4318` |

### Provider variables

Referenced from `gateway.yaml`, not prefixed:

| Variable | Used by |
|---|---|
| `OLLAMA_BASE_URL` | `ollama` provider (default `http://localhost:11434`) |
| `GROQ_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` | the matching providers. Unset means the provider is disabled |

## `config/gateway.yaml`

Three sections. `${VAR}` and `${VAR:-default}` are replaced from the
environment before the file is parsed.

### `providers`

```yaml
providers:
  <name>:
    type: openai | anthropic | ollama | mock | fault
    base_url: https://...          # optional for anthropic and ollama
    api_key_env: SOME_ENV_VAR      # name of the variable holding the key
    timeout_seconds: 180           # per-attempt timeout override
    enabled: true
```

| Field | Applies to | Meaning |
|---|---|---|
| `type` | all | Which adapter to use. `openai` covers every OpenAI-compatible API |
| `base_url` | HTTP types | Upstream base URL. For `openai` types include the `/v1` suffix |
| `api_key_env` | `openai`, `anthropic` | If the variable is unset or empty, the provider is disabled at startup |
| `timeout_seconds` | HTTP types | Overrides `GATEWAY_REQUEST_TIMEOUT_SECONDS` |
| `enabled` | all | `false` disables without deleting |
| `supports_tools` | all | Override the adapter's default (`openai`: true, others: false) |
| `stream_usage` | `openai` | Send `stream_options.include_usage` upstream. Set `false` for servers that reject it |
| `default_max_tokens` | `anthropic` | Used when the client sends no `max_tokens` (default 1024) |
| `latency_ms`, `jitter_ms`, `chunk_delay_ms` | `mock`, `fault` | Simulated latency |

Adding any OpenAI-compatible service needs no code:

```yaml
  together:
    type: openai
    base_url: https://api.together.xyz/v1
    api_key_env: TOGETHER_API_KEY
```

### `models` (routes)

```yaml
models:
  <public-name>:
    strategy: priority | cheapest | fastest      # default: priority
    kind: chat | embedding                       # default: chat
    targets:
      - provider/upstream-model                  # shorthand
      - {provider: openai, model: gpt-4o-mini}   # long form
```

- The public name is what clients put in `"model"`. It must not contain `/`.
- `priority` keeps the listed order. `cheapest` sorts by input + output price.
  `fastest` sorts by observed latency (an exponentially weighted moving
  average), trying never-observed targets first.
- Targets whose provider is disabled are skipped. A route with none left
  returns 503 `no_provider_available`.
- Any enabled provider is also reachable as `"<provider>/<model>"` with no
  route entry and no failover.
- Embedding routes should list one target, or the same model on several
  providers. Vectors from different models are not comparable.

### `pricing`

```yaml
pricing:
  <provider>:
    <upstream-model>: {input: 0.15, output: 0.60}    # USD per 1,000,000 tokens
```

Missing entries cost 0. The shipped figures are examples; check each
provider's pricing page. The prices on the `mock` providers are invented so
that budgets can be demonstrated offline.

## Recommended settings beyond local development

```
GATEWAY_ADMIN_KEY=<long random string>
GATEWAY_BOOTSTRAP_KEY=
GATEWAY_REDIS_URL=redis://...
GATEWAY_DATABASE_URL=postgresql+asyncpg://...
GATEWAY_LOG_JSON=true
GATEWAY_OTEL_ENABLED=true
```

Remove the `mock` and `flaky` providers and their routes from `gateway.yaml`
when deploying for real use.
