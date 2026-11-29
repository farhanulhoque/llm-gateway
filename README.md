# LLM Gateway

An OpenAI-compatible proxy that every LLM request in an organisation can route
through. Applications switch to it by changing one line (the base URL) and get
provider failover, per-team rate limits and budgets, verified response caching,
and full observability.

```
                        ┌────────────────────────── LLM Gateway ───────────────────────────┐
 your app               │                                                                  │      OpenAI
 (OpenAI SDK,   ───────▶│  auth ─▶ rate limit ─▶ budget ─▶ cache ─▶ router ─▶ failover ────┼────▶ Anthropic
  base_url changed)     │   │          │           │         │                    │        │      Groq
                ◀───────│  keys     Redis       spend    exact +              circuit      │      Ollama (local)
                        │  teams    Lua         counter  verified             breakers     │
                        │                                semantic                          │
                        └──────────── usage log ─ Prometheus metrics ─ OTel traces ────────┘
```

## What it does

| Area | What you get |
|---|---|
| **API** | OpenAI-compatible `/v1/chat/completions` (streaming and non-streaming), `/v1/embeddings`, `/v1/models` |
| **Providers** | OpenAI and any OpenAI-compatible API (Groq, …), Anthropic, Ollama, plus built-in mock and fault-injection providers |
| **Resilience** | Ordered failover with timeouts, per-provider circuit breakers, correct streaming failover semantics |
| **Routing** | Named routes with `priority`, `cheapest` or `fastest` ordering; direct `provider/model` addressing |
| **Tenancy** | Teams and hashed API keys; per-team and per-key token-bucket rate limits (atomic Redis Lua script) |
| **Cost** | Token and cost accounting per request; per-team monthly budgets with a hard cutoff |
| **Caching** | Exact-match cache, plus a semantic cache that **verifies** candidates before serving them |
| **Observability** | Prometheus metrics, Grafana dashboard, OpenTelemetry traces, structured logs with request ids |
| **Ops** | Docker Compose stack, admin API, load-test and demo scripts, 120 automated tests |

## Quick start (no Docker, no API keys, no GPU)

Requires Python 3.11 or newer.

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows   (macOS/Linux: source .venv/bin/activate)
pip install -r requirements-dev.txt
copy .env.example .env            # Windows   (macOS/Linux: cp .env.example .env)
python -m app
```

The gateway is now on http://localhost:8000 (interactive API docs at `/docs`).
Open **http://127.0.0.1:8000/** for the browser console: a chat playground that shows
each reply's provider, cache hits and failover attempts, plus usage, provider health
with click-to-break fault injection, and team/key management (the admin pages ask for
`GATEWAY_ADMIN_KEY`).
In a second terminal, take the tour:

```bash
python scripts/demo.py
```

It walks through chat, streaming, failover with a circuit breaker opening,
rate limiting, a budget cutoff and the cache, using only built-in mock
providers. To use a real model, see [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md).

Call it like OpenAI:

```bash
curl http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer sk-gw-dev-local" \
  -H "Content-Type: application/json" \
  -d "{\"model\": \"mock\", \"messages\": [{\"role\": \"user\", \"content\": \"hello\"}]}"
```

```python
from openai import OpenAI

client = OpenAI(base_url="http://localhost:8000/v1", api_key="sk-gw-dev-local")   # the one-line change
reply = client.chat.completions.create(model="local", messages=[{"role": "user", "content": "hello"}])
```

Run the tests with `python -m pytest`.

## Documentation

| Document | Read it for |
|---|---|
| [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md) | Setup in VS Code, connecting Ollama and cloud providers, Docker stack |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Components, request flow, data model, where each file fits |
| [docs/CONCEPTS.md](docs/CONCEPTS.md) | Every concept used here explained from scratch, with pointers into the code |
| [docs/SEMANTIC_CACHE.md](docs/SEMANTIC_CACHE.md) | The verified semantic cache: design, measured results, limits |
| [docs/DESIGN_DECISIONS.md](docs/DESIGN_DECISIONS.md) | Trade-offs, known limitations, comparison with LiteLLM and others |
| [docs/LOAD_TESTING.md](docs/LOAD_TESTING.md) | Method and measured numbers |
| [docs/CONFIGURATION.md](docs/CONFIGURATION.md) | Every setting and the `gateway.yaml` format |
| [docs/API.md](docs/API.md) | Endpoint reference, headers, error codes |
| [docs/OPERATIONS.md](docs/OPERATIONS.md) | Docker, Grafana, tracing, deployment, PostgreSQL, security checklist |

## Project layout

```
app/
  main.py              application factory, error handlers
  gateway.py           the request pipeline (start reading here)
  settings.py          environment-driven settings        config.py   gateway.yaml loader
  schemas.py           OpenAI wire shapes                 errors.py   OpenAI-style errors
  auth.py              API-key authentication             cost.py     pricing, token estimates
  api/                 HTTP routes: v1 (public), admin, ops (health, metrics), playground (console)
  static/              the browser console: index.html, app.css, app.js (no build step)
  core/                router.py, failover.py, breaker.py
  providers/           base.py + openai_compat, anthropic, ollama, mock (incl. fault injection)
  limits/              ratelimit.py (token bucket + Lua), budget.py
  cache/               manager.py, guard.py, semantic.py, embedder.py
  storage/             db.py, models.py, kv.py (Redis / memory), usage_writer.py
  observability/       metrics.py, tracing.py
config/gateway.yaml    providers, routes, pricing
scripts/               demo.py, loadtest.py, eval_semantic_cache.py
eval/                  labelled query pairs for the semantic-cache evaluation
observability/         Prometheus config, Grafana provisioning and dashboard
tests/                 123 tests
```

## What has and has not been verified

Verified by automated tests and by running the gateway: the full pipeline on
mock providers, both state backends (in-memory and a real Redis 7), streaming,
client disconnects, trace export, and the load tests in `docs/LOAD_TESTING.md`.
The official OpenAI Python SDK was run against it as a client (chat, streaming,
embeddings, model list, error mapping). A clean copy of this folder was
installed into a fresh virtual environment and passed the tests and the demo.

Not yet verified, because the environment this was built in had no GPU, no
provider keys and no access to Docker Hub:

- **Real providers.** The Ollama, Anthropic and OpenAI adapters are tested
  against simulated servers written from each API's documented wire format,
  not against the real services. Expect to fix small details on first contact.
- **The LLM judge of the semantic cache.** Its control flow is tested with
  scripted verdicts. Its accuracy with a real model has not been measured.
- **The Docker Compose stack.** `docker-compose.yml` passes `docker compose config`,
  and the gateway was run with the same environment outside Docker, but the
  images were never pulled or started. The Grafana dashboard JSON was generated
  but not rendered.
- **Windows.** Developed and tested on Linux with Python 3.13. Dependency
  wheels were confirmed to exist for Windows on Python 3.11 to 3.14.

`docs/GETTING_STARTED.md` has a short checklist for closing each of these.
