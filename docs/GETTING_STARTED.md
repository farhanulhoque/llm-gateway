# Getting started

This takes you from the unzipped folder to a gateway serving a real local
model, in stages. Each stage works on its own, so stop wherever you like.

| Stage | Needs | Time |
|---|---|---|
| 1. Run it with mock providers | Python 3.11+ | 5 min |
| 2. Tour the features | stage 1 | 5 min |
| 3. Connect a local model (Ollama) | a GPU or patience | 15 min |
| 4. Add a free cloud provider (Groq) | a free API key | 5 min |
| 5. Point a real client at it | stage 1 | 5 min |
| 6. Run the full Docker stack | Docker Desktop | 15 min |
| 7. Turn on the full semantic cache | stage 3 | 10 min |

Commands are shown for Windows (PowerShell or cmd). Where macOS/Linux differs,
the alternative is in a comment.

## 1. Run it with mock providers

Check your Python version first. It must be 3.11 or newer.

```bash
python --version
```

Open the `llm-gateway` folder in VS Code (File → Open Folder), open a terminal
(Terminal → New Terminal), and run:

```bash
python -m venv .venv
.venv\Scripts\activate                 # macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
copy .env.example .env                 # macOS/Linux: cp .env.example .env
python -m app
```

If PowerShell refuses to run the activate script, run
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, or use the cmd
terminal instead.

When VS Code asks whether to use the new virtual environment for the workspace,
say yes. If it does not ask: `Ctrl+Shift+P` → "Python: Select Interpreter" →
choose the one inside `.venv`.

You should see log lines ending with:

```
gateway started: state=memory cache=True semantic=True routes=mock, demo-failover, local, ...
Uvicorn running on http://0.0.0.0:8000
```

The warning about default development credentials is expected for local use.
`provider groq disabled: env var GROQ_API_KEY is not set` is also normal: a
provider without a key is simply skipped.

Check it from a second terminal (activate the venv there too):

```bash
curl http://localhost:8000/health
curl http://localhost:8000/v1/chat/completions -H "Authorization: Bearer sk-gw-dev-local" -H "Content-Type: application/json" -d "{\"model\": \"mock\", \"messages\": [{\"role\": \"user\", \"content\": \"hello\"}]}"
```

Or open http://localhost:8000/docs, click **Authorize**, paste
`sk-gw-dev-local`, and send requests from the browser.

Instead of the terminal you can press **F5** in VS Code and pick "Run gateway".
That runs it under the debugger, so breakpoints work. A good first breakpoint
is the top of `Gateway._chat` in `app/gateway.py`: step through one request and
you will see the entire pipeline.

Run the tests:

```bash
python -m pytest
```

Expect `116 passed, 4 skipped`. The four skipped tests exercise the Redis
backend and run only when a Redis server is listening on `localhost:6379`, in
which case you get `120 passed`. With Docker installed, one command provides
that Redis: `docker run --rm -p 6379:6379 redis:7-alpine`. To run the gateway
itself against it, set `GATEWAY_REDIS_URL=redis://localhost:6379/0` in `.env`.

## 2. Tour the features

With the gateway running:

```bash
python scripts/demo.py
```

What you are looking at, section by section:

1. **Chat.** A normal request. The `x-gateway-*` response headers tell you which
   provider and model served it, whether the cache was involved, and how many
   attempts it took.
2. **Streaming.** Tokens arrive as server-sent events.
3. **Failover and circuit breaker.** The script breaks the `flaky` provider
   through the admin API. Requests still succeed, served by the fallback
   (`attempts: 2`). After five consecutive failures the breaker opens and the
   dead provider is skipped without being tried.
4. **Rate limiting.** A team with a burst of 5: the 6th rapid request gets
   HTTP 429 with a `Retry-After` header. Another team is unaffected.
5. **Budget.** A team with a $0.0001 budget is cut off with HTTP 402 once its
   recorded spend reaches the budget.
6. **Cache.** An identical request is an `exact` hit. A paraphrase is a
   `semantic` hit. "capital of Germany" and "is it **not** safe" are refused
   even though they look almost identical to cached questions.
7. **Usage.** Per-team cost and token totals.

Then look at the raw metrics the dashboard is built from:
http://localhost:8000/metrics

## 3. Connect a local model (Ollama)

1. Install Ollama from https://ollama.com/download and start it.
2. Pull a model. A 7–8B model is fast on a modern GPU:

   ```bash
   ollama pull llama3.1:8b
   ollama run llama3.1:8b "Say hello in five words"
   ```

3. Restart the gateway and call the `local` route:

   ```bash
   curl http://localhost:8000/v1/chat/completions -H "Authorization: Bearer sk-gw-dev-local" -H "Content-Type: application/json" -d "{\"model\": \"local\", \"messages\": [{\"role\": \"user\", \"content\": \"Explain a circuit breaker in two sentences\"}]}"
   ```

The response header `x-gateway-provider: ollama` confirms where it went. The
first call is slow because Ollama loads the model into GPU memory.

To use a different model, either edit the `local` route in
`config/gateway.yaml`, or address it directly without editing anything:
`"model": "ollama/qwen2.5:7b"`.

**This is the first contact between the Ollama adapter and a real Ollama
server.** If something is off, the error body lists every attempt with the
upstream's message, and `app/providers/ollama.py` is about 120 lines.
`tests/test_providers.py` shows the wire format the adapter expects.

## 4. Add a free cloud provider (Groq)

Groq has a free tier and speaks the OpenAI protocol, so it exercises the same
adapter OpenAI uses.

1. Create a key at https://console.groq.com/keys.
2. Put it in `.env`:

   ```
   GROQ_API_KEY=gsk_...
   ```

3. Restart. The startup log now lists `groq` among enabled providers.
4. Call the `fast` route. It tries Groq first and falls back to your local model:

   ```bash
   curl -i http://localhost:8000/v1/chat/completions -H "Authorization: Bearer sk-gw-dev-local" -H "Content-Type: application/json" -d "{\"model\": \"fast\", \"messages\": [{\"role\": \"user\", \"content\": \"hi\"}]}"
   ```

To see real failover between a cloud provider and your GPU: put a deliberately
wrong value in `GROQ_API_KEY`, restart, and call `fast` again. Groq answers 401,
the gateway fails over, and the header reads `x-gateway-provider: ollama`,
`x-gateway-attempts: 2`.

Model names change over time. If Groq rejects `llama-3.1-8b-instant`, check
their current model list and update `config/gateway.yaml`. The same applies to
the OpenAI and Anthropic entries, and to every number in the `pricing` section,
which are examples to be checked against each provider's pricing page.

OpenAI and Anthropic work the same way: set `OPENAI_API_KEY` or
`ANTHROPIC_API_KEY` and the `smart` route starts including them.

## 5. Point a real client at it

Any OpenAI SDK works. The only change is the base URL and the key.

```bash
pip install openai
```

```python
from openai import OpenAI

client = OpenAI(base_url="http://localhost:8000/v1", api_key="sk-gw-dev-local")

# non-streaming
reply = client.chat.completions.create(
    model="local",
    messages=[{"role": "user", "content": "What is a token bucket?"}],
)
print(reply.choices[0].message.content)

# streaming
for chunk in client.chat.completions.create(
    model="local", stream=True,
    messages=[{"role": "user", "content": "Count to five"}],
):
    if chunk.choices:
        print(chunk.choices[0].delta.content or "", end="", flush=True)

# embeddings (after: ollama pull nomic-embed-text)
vectors = client.embeddings.create(model="embed", input=["hello world"])
print(len(vectors.data[0].embedding))
```

This is how the RAG project will use the gateway: it needs chat completions
and embeddings, and both are here behind one key.

Create a separate team and key for each application instead of sharing the
bootstrap key:

```bash
curl -X POST http://localhost:8000/admin/teams -H "Authorization: Bearer admin-dev-local" -H "Content-Type: application/json" -d "{\"name\": \"rag-app\", \"monthly_budget_usd\": 5, \"rpm\": 120}"
curl -X POST http://localhost:8000/admin/keys -H "Authorization: Bearer admin-dev-local" -H "Content-Type: application/json" -d "{\"team\": \"rag-app\", \"name\": \"dev\"}"
```

The second call returns the key once. Only its hash is stored.

## 6. Run the full Docker stack

Needs Docker Desktop. This starts the gateway with Redis, Prometheus, Grafana
and Jaeger.

```bash
docker compose up --build
```

| URL | What |
|---|---|
| http://localhost:8000 | gateway |
| http://localhost:3000 | Grafana, dashboard "LLM Gateway" (no login) |
| http://localhost:9090 | Prometheus |
| http://localhost:16686 | Jaeger traces |

Generate traffic so the dashboard has something to show:

```bash
python scripts/loadtest.py --model demo-failover --requests 3000 --concurrency 20
python scripts/demo.py
```

While the load test runs, break the primary provider and watch the "Circuit
breaker state" and "Failovers" panels react:

```bash
curl -X PUT http://localhost:8000/admin/providers/flaky/fault -H "Authorization: Bearer admin-dev-local" -H "Content-Type: application/json" -d "{\"mode\": \"error\"}"
```

Notes:

- Ollama stays on your host machine, where the GPU is. The container reaches it
  at `host.docker.internal:11434`. On Docker Desktop this works as is. On
  Linux, start Ollama with `OLLAMA_HOST=0.0.0.0` so it accepts connections from
  the Docker network.
- The default 600 requests/minute team limit will throttle a load test. Raise
  it for the default team first:
  `curl -X PATCH http://localhost:8000/admin/teams/default -H "Authorization: Bearer admin-dev-local" -H "Content-Type: application/json" -d "{\"rpm\": 600000}"`
- **This stack has not been started end to end yet.** The compose file is
  syntactically valid and the gateway was run with the same environment
  variables outside Docker. If an image tag has been retired or a Grafana panel
  renders oddly, that is the kind of thing to expect. The dashboard is
  generated by `observability/grafana/build_dashboard.py`, so panels are easy
  to adjust.

## 7. Turn on the full semantic cache

The `.env.example` configuration uses the built-in lexical embedder and no
judge. That is enough to see the mechanism. For real paraphrase matching, use
an embedding model and add the LLM judge:

```bash
ollama pull nomic-embed-text
```

In `.env`:

```
GATEWAY_SEMANTIC_EMBEDDER=provider
GATEWAY_SEMANTIC_EMBEDDING_MODEL=embed
GATEWAY_SEMANTIC_THRESHOLD=0.88
GATEWAY_SEMANTIC_JUDGE_MODEL=judge
```

Restart, then measure it on the labelled pairs, through the running gateway:

```bash
python scripts/eval_semantic_cache.py --gateway http://localhost:8000 --embed-model embed --judge-model judge --thresholds 0.80,0.85,0.88,0.92
```

Pick the threshold from that output, not from the example value above. The
right number depends on the embedding model. `docs/SEMANTIC_CACHE.md` explains
how to read the results and what they do and do not prove.

Use a model that answers directly as the judge. Reasoning models that emit
their thinking first will run out of the 8-token budget and be treated as
"different", which is safe but means no semantic hits.

## Checklist: things not yet verified

- [ ] Stage 3 works against a real Ollama (chat, streaming, token counts).
- [ ] `ollama/nomic-embed-text` works through `/v1/embeddings`.
- [ ] Stage 4 works against Groq, including a streamed response with usage.
- [ ] `docker compose up --build` starts all five services.
- [ ] The Grafana dashboard renders every panel with live data.
- [ ] `python -m pytest` passes on your machine and Python version.
- [ ] Load test re-run on your hardware (`docs/LOAD_TESTING.md`), numbers recorded.
- [ ] Semantic-cache evaluation run with a real embedder and judge, numbers recorded.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `ModuleNotFoundError` on start | The virtual environment is not active in this terminal. Activate it. |
| HTTP 401 `invalid_api_key` | Wrong key, or `.env` changed `GATEWAY_BOOTSTRAP_KEY` after the key was created. The demo key is `sk-gw-dev-local`. |
| HTTP 502 with `ConnectError` for `ollama` | Ollama is not running, or not on port 11434. |
| HTTP 502 with `HTTP 404 ... not found` for `ollama` | The model is not pulled. `ollama pull <name>`. |
| HTTP 503 `no_provider_available` | Every provider behind that route is disabled (missing API key). |
| HTTP 503 `all_providers_unavailable` | Circuit breakers are open. Wait 30 s or `POST /admin/providers/<name>/breaker/reset`. |
| HTTP 429 during a load test | The default team limit is 600 requests/minute. Raise it (see stage 6). |
| Port 8000 already in use | Set `GATEWAY_PORT=8001` in `.env`. |
| Settings in `.env` seem ignored | A real environment variable with the same name wins over `.env`. |
| Want a clean slate | Stop the gateway and delete `gateway.db`, `gateway.db-wal`, `gateway.db-shm`. |
