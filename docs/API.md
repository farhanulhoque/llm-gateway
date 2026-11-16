# API reference

Base URL: `http://localhost:8000`. Interactive documentation (OpenAPI) is at
`/docs`.

## Authentication

| Endpoints | Header |
|---|---|
| `/v1/*` | `Authorization: Bearer <api key>` |
| `/admin/*` | `Authorization: Bearer <admin key>` |
| `/health`, `/ready`, `/metrics`, `/docs` | none |

`/metrics`, `/ready` and `/docs` are unauthenticated. Do not expose them to the
internet; keep them on an internal network or behind your proxy.

## Public API (OpenAI-compatible)

### `POST /v1/chat/completions`

Body: the OpenAI Chat Completions request.

| Field | Notes |
|---|---|
| `model` | A route name from `gateway.yaml` (see `GET /v1/models`), or `provider/model` |
| `messages` | Required, at least one. `content` may be a string or a list of content parts |
| `stream` | `true` for server-sent events |
| `stream_options.include_usage` | With `stream`, adds a final chunk carrying `usage` |
| `temperature`, `top_p`, `max_tokens`, `max_completion_tokens`, `stop` | Translated for every provider |
| `tools`, `tool_choice`, `response_format`, `seed`, anything else | Forwarded unchanged to OpenAI-type providers. Requests with `tools` are routed only to providers that support them |
| `n` | Only `1` |

```bash
curl http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer sk-gw-dev-local" -H "Content-Type: application/json" \
  -d '{"model": "mock", "messages": [{"role": "user", "content": "hello"}]}'
```

Response: an OpenAI `chat.completion` object. `model` echoes the name you
sent; the provider and model that actually answered are in the headers.

Request headers the gateway understands:

| Header | Effect |
|---|---|
| `x-gateway-cache: bypass` (or `Cache-Control: no-cache` / `no-store`) | Skip cache lookup and store for this request |
| `x-request-id` | Use this id instead of generating one |
| `traceparent` | Join the caller's OpenTelemetry trace |

Response headers:

| Header | Meaning |
|---|---|
| `x-request-id` | Id for this request; appears in logs and the usage record |
| `x-gateway-provider`, `x-gateway-model` | The target that produced the answer (for a cache hit: the one that originally produced it) |
| `x-gateway-attempts` | Targets considered, including ones skipped by an open breaker. `0` for a cache hit, `2` or more means failover happened |
| `x-gateway-cache` | `miss`, `exact`, `semantic` or `bypass` |
| `x-gateway-similarity` | Similarity of the cached question, on semantic hits |
| `x-ratelimit-remaining-requests` | Tokens left in the tightest bucket |
| `Retry-After` | On 429: seconds until a token is available |

#### Streaming

`"stream": true` returns `text/event-stream`. Each event is
`data: <chat.completion.chunk JSON>` followed by a blank line; the stream ends
with `data: [DONE]`.

If the provider fails after the stream has started, the gateway sends one
final event and closes without `[DONE]`:

```
data: {"error": {"message": "Upstream stream interrupted: ...", "type": "upstream_error", "code": "stream_interrupted"}}
```

If every provider fails before the first chunk, the response is an ordinary
JSON error with a 5xx status, not a stream.

### `POST /v1/embeddings`

```bash
curl http://localhost:8000/v1/embeddings \
  -H "Authorization: Bearer sk-gw-dev-local" -H "Content-Type: application/json" \
  -d '{"model": "mock-embed", "input": ["first text", "second text"]}'
```

`input` is a string or a list of strings. `model` must be a route with
`kind: embedding`. Returns the OpenAI embeddings list shape. Rate limits,
budgets and usage accounting apply; the response cache does not.

### `GET /v1/models`

Routes that currently have at least one enabled provider.

## Errors

All errors use OpenAI's envelope:

```json
{"error": {"message": "...", "type": "...", "param": null, "code": "..."}}
```

| Status | `code` | When |
|---|---|---|
| 400 | `invalid_request` | Body failed validation (`param` names the field) |
| 400 | `unsupported_parameter` | `n` other than 1 |
| 400 | `tools_not_supported` | `tools` sent to a route with no capable provider |
| 400 | `model_kind_mismatch` | Chat request to an embedding route or the reverse |
| 400 / 413 / 422 | `upstream_rejected` | A provider judged the request invalid. Not retried elsewhere |
| 401 | `missing_api_key`, `invalid_api_key`, `invalid_admin_key` | |
| 402 | `budget_exceeded` | The team's monthly budget is used up |
| 404 | `model_not_found` | Unknown route or provider |
| 429 | `rate_limit_exceeded` | Token bucket empty; see `Retry-After` |
| 502 | `upstream_error` | Every target failed |
| 503 | `no_provider_available` | No enabled provider behind the route |
| 503 | `all_providers_unavailable` | Every target's circuit breaker is open |
| 504 | `upstream_timeout` | Every target failed and the last one timed out |

502, 503 and 504 include `attempts`: one entry per target with `provider`,
`model`, `outcome` (`error`, `timeout`, `circuit_open`), upstream `status`,
`latency_ms` and the upstream error text.

## Admin API

All under `/admin`, all requiring the admin key.

### Teams

| Method and path | Body | Result |
|---|---|---|
| `POST /admin/teams` | `{"name", "monthly_budget_usd"?, "rpm"?, "burst"?}` | 201 with the team. 409 if the name exists |
| `GET /admin/teams` | | All teams with `spend_this_month_usd` |
| `PATCH /admin/teams/{id or name}` | Any of `monthly_budget_usd`, `rpm`, `burst`. Send `null` to clear | Updated team. Applies immediately on this instance |

`monthly_budget_usd: null` means unlimited. `rpm: null` uses
`GATEWAY_DEFAULT_TEAM_RPM`; `rpm: 0` means unlimited.

### Keys

| Method and path | Body | Result |
|---|---|---|
| `POST /admin/keys` | `{"team": "<id or name>", "name"?, "rpm"?}` | 201 with the key record and `"key": "sk-gw-..."`. **The secret is returned only here** |
| `GET /admin/keys?team=<id or name>` | | Key records with a short prefix, never the secret |
| `DELETE /admin/keys/{key_id}` | | Revokes the key |

### Usage

`GET /admin/usage?team=<id or name>&days=<n>`

Aggregated by team, provider, model and cache outcome: request count, token
totals, cost and mean latency. Without `days` the window is the current
calendar month (UTC).

### Providers

| Method and path | Purpose |
|---|---|
| `GET /admin/providers` | Every provider: enabled or the reason it is not, circuit state, consecutive failures, fault settings, latency averages |
| `PUT /admin/providers/{name}/fault` | Inject failures into a `type: fault` provider |
| `POST /admin/providers/{name}/breaker/reset` | Force a breaker closed |

Fault body:

```json
{"mode": "flaky", "fail_rate": 0.3, "status": 503}
```

| `mode` | Behaviour |
|---|---|
| `none` | Healthy |
| `error` | Every call fails with `status` (default 503) |
| `flaky` | Each call fails with probability `fail_rate` |
| `timeout` | Every call hangs until the gateway's timeout |
| `slow` | Adds `extra_latency_ms` to every call |
| `midstream` | Streams die after `fail_after_chunks` chunks |

### Cache

| Method and path | Purpose |
|---|---|
| `GET /admin/cache` | Settings, embedder, threshold, judge, entry counts |
| `DELETE /admin/cache` | Remove all exact and semantic entries |

## Operational endpoints

| Path | Purpose |
|---|---|
| `GET /health` | Liveness. Always `{"status": "ok"}` while the process runs |
| `GET /ready` | Readiness: database reachable and at least one provider enabled. 503 otherwise |
| `GET /metrics` | Prometheus text format |
