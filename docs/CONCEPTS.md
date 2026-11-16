# Concepts

Every idea this project relies on, explained from scratch, with a pointer to
where it lives in the code and questions to test yourself with. Read a section,
then read the file it points to. The order follows the request pipeline.

Each section ends with **Check yourself** questions. If you can answer them
out loud without looking, you can defend that part of the design.

---

## 1. Reverse proxy and API compatibility

A reverse proxy sits in front of one or more servers and forwards client
requests to them. The client talks to the proxy as if it were the real
service. This gateway is a reverse proxy for LLM APIs.

"OpenAI-compatible" means it accepts the same request body and returns the
same response body as OpenAI's `/v1/chat/completions`. A client built for
OpenAI cannot tell the difference, so adopting the gateway is a one-line
change: the base URL.

Compatibility is a contract with a detail that matters: clients send many
optional fields. A strict schema would reject a request the moment a client
used a field we had not modelled. So the request models use `extra="allow"`:
known fields are validated, unknown ones are kept and forwarded.

**Code:** `app/schemas.py`, `app/api/v1.py`.

**Check yourself**
- Why is the internal canonical format the OpenAI shape rather than something custom?
- What breaks if the request model rejects unknown fields?
- Why does the response report the model name the client asked for, and expose the real one in a header?

---

## 2. Async I/O and the event loop

A gateway spends almost all of its time waiting: for the provider to answer,
for Redis, for the database. With threads, each waiting request holds a
thread. With `async`, one thread runs an event loop: when a request hits an
`await` on a socket, the loop parks it and runs another. Thousands of requests
can be in flight on one thread because none of them is using the CPU while it
waits.

The rule that follows: never do slow CPU work or blocking I/O on the event
loop, because while that runs nothing else does. Blocking work goes to a
thread (`asyncio.to_thread`) or another process.

The rule has a cost side that is easy to miss. Handing work to a thread costs
scheduling overhead. In this project the built-in embedder takes about 40
microseconds, and `asyncio.to_thread` costs about 180. Offloading made it
slower, so it runs inline (`app/cache/embedder.py`). Measure before applying
the rule.

A useful consequence of single-threaded async: code between two `await`s
cannot be interrupted by another request. The in-memory rate limiter and the
circuit breaker use this instead of locks.

A trap this project hit: FastAPI runs plain `def` dependencies in a thread
pool. Dependencies here are `async def` so that no request pays a thread hop.

**Code:** everywhere; see `MemoryRateLimiter.acquire` for the no-lock reasoning.

**Check yourself**
- Why is async a good fit for a proxy and a poor fit for image resizing?
- What happens to every in-flight request if one handler calls `time.sleep(2)`?
- When is running CPU work inline the right call?

---

## 3. Provider abstraction (programming to an interface)

OpenAI, Anthropic and Ollama have different endpoints, field names, streaming
formats and error conventions. If the pipeline knew about each, every feature
would need three implementations.

Instead there is one small interface (`chat`, `stream`, `embed`) and one
adapter per provider that translates in both directions. Above the adapters,
all providers look identical, so failover can treat them as interchangeable
and adding a provider touches one file.

This is the adapter pattern. The abstraction "leaks" where providers cannot do
the same things: Anthropic needs `max_tokens` and a first message from the
user; only the OpenAI-type adapter passes tool calls through. Those leaks are
handled explicitly (a capability flag, a specific error class) rather than
hidden.

**Code:** `app/providers/base.py`, then compare `openai_compat.py`,
`anthropic.py`, `ollama.py`. `tests/test_providers.py` shows each wire format.

**Check yourself**
- What three things does each adapter translate?
- How does the router avoid sending a tool-calling request to a provider that cannot handle it?
- Why is the mock provider part of the product and not only of the tests?

---

## 4. Timeouts, retries and failover

A request to a remote service can fail in three ways: it errors, it never
answers, or it answers slowly. Without a timeout the second case holds
resources forever, so every upstream call has one.

**Retry** means trying the same thing again. **Failover** means trying a
different thing. This gateway fails over: when a target fails, the next target
in the route is tried.

Retries are dangerous when done naively. If a provider is struggling and every
client retries three times, load on it triples exactly when it can least
handle it (a retry storm). Failing over to a different provider avoids
feeding the struggling one.

Not every error should move on to the next target. A 400 means the request
itself is malformed, and every provider will reject it. Those are returned to
the client immediately. A 429, 5xx, timeout or connection error is about the
provider, so the next one gets a chance.

A total deadline bounds the whole sequence so three targets with a 120-second
timeout cannot make a client wait six minutes.

**Idempotency** is the property that doing something twice has the same effect
as doing it once. Retrying is only safe for idempotent operations. A chat
completion has no side effects on the provider (beyond cost), so re-sending it
elsewhere is safe. That would not be true for, say, a payment.

**Code:** `app/core/failover.py`, error classification in `app/providers/base.py`.

**Check yourself**
- Why is a 400 not retried but a 429 is?
- What is a retry storm and how does failover reduce the risk?
- If a timed-out request actually completed upstream, what did it cost? (Tokens were billed and the answer was discarded: a known, accepted cost of timeouts.)

---

## 5. Circuit breaker

Timeouts protect one request. They do not stop the next thousand requests from
each waiting for the same dead provider to time out. A circuit breaker
remembers.

```
CLOSED ──(5 failures in a row)──▶ OPEN ──(30 s cool-down)──▶ HALF_OPEN
   ▲                                ▲                            │
   └────────(probe succeeds)────────┼────────────────────────────┤
                                    └──────(probe fails)─────────┘
```

- **Closed:** normal. Calls go through. Count consecutive failures.
- **Open:** the provider is presumed dead. Calls are skipped instantly, so
  requests go straight to the fallback with no added latency.
- **Half-open:** after the cool-down, let exactly one request through as a
  probe. If it works, close. If not, open again.

The name comes from electrical breakers: when something is wrong, cut the
circuit rather than keep pushing current into the fault.

Details worth knowing in this implementation:

- A request-level error (400) counts as a *success* for the breaker: the
  provider answered correctly.
- A cancelled call records no verdict and frees its probe slot, so a client
  disconnect during the probe cannot leave the breaker stuck half-open.
- Breakers are per process, by design (see `ARCHITECTURE.md`).
- "Consecutive failures" is simple but trigger-happy for a provider that fails
  a fifth of the time. The load test shows this, and `DESIGN_DECISIONS.md`
  discusses the alternative (failure rate over a rolling window).

**Code:** `app/core/breaker.py` (about 120 lines), `tests/test_breaker.py`.

**Check yourself**
- What does the half-open state exist for? What goes wrong with only open and closed?
- Why allow only one probe?
- Why not share breaker state between gateway instances through Redis?

---

## 6. Fault injection

You cannot wait for a real outage to find out whether failover works. Fault
injection means causing failures on purpose, in a controlled way. The
`fault` provider type can be switched at runtime to return errors, hang, slow
down, fail randomly, or die mid-stream:

```
PUT /admin/providers/flaky/fault   {"mode": "error", "status": 503}
```

Because the failures are deterministic, the resilience tests are too. This is
the same idea as chaos engineering, at the scale of one process.

**Code:** `FaultProvider` in `app/providers/mock.py`, `tests/test_failover.py`.

---

## 7. Server-sent events (streaming)

LLMs produce text token by token. Streaming sends each piece as it is
generated, so the user sees output immediately instead of after 20 seconds.

SSE is a simple format over one long-lived HTTP response:

```
data: {"choices":[{"delta":{"content":"Hel"}}]}

data: {"choices":[{"delta":{"content":"lo"}}]}

data: [DONE]
```

Each event is a `data:` line followed by a blank line. OpenAI ends with the
literal `[DONE]`.

What makes streaming hard in a gateway:

1. **Failover has a deadline: the first byte.** Once anything is sent, the
   status code is committed and tokens cannot be recalled. The gateway
   therefore obtains the first chunk from a provider before sending anything,
   and can only fail over until then.
2. **Mid-stream failure** can only be reported in-band, as an error event.
3. **Usage arrives at the end**, if at all. The gateway asks OpenAI-style
   providers for it (`stream_options.include_usage`) and falls back to an
   estimate from the text it forwarded.
4. **Clients disconnect.** The gateway must notice, close the upstream
   connection so it stops paying for tokens nobody will read, and still record
   what was consumed.
5. **Formats differ.** OpenAI uses uniform chunks, Anthropic typed events,
   Ollama newline-delimited JSON. Adapters normalise all three.

**Code:** `Gateway._serve_stream` and `_finish_stream` in `app/gateway.py`,
`FailoverExecutor.open_stream`, `tests/test_streaming.py`.

**Check yourself**
- Why can the gateway not fail over after the first token?
- A client closes the tab mid-answer. What should happen upstream, and what gets billed?
- Why is the response `200` even when the stream later fails?

---

## 8. Authentication and API keys

**Authentication** establishes who is calling. **Authorization** decides what
they may do. Here a key identifies a team, and the team's limits and budget
are the authorization.

Keys are stored as SHA-256 hashes. If the database leaks, the keys do not. The
secret is shown once, at creation.

Passwords need slow hashes (bcrypt, argon2) because humans choose guessable
passwords and attackers try billions of guesses. API keys here are 256 random
bits. There is nothing to guess, so a fast hash is safe, and it has to be fast
because it runs on every request.

Lookups are cached in memory for 30 seconds so the database is not on the hot
path. The cost is that a revocation takes up to 30 seconds to reach other
instances. Unknown keys are cached too, so a flood of invalid keys cannot
hammer the database.

The admin key is compared with `hmac.compare_digest`, which takes the same
time whether the first or the last character differs. An ordinary `==` returns
at the first mismatch, and that timing difference can be measured to recover a
secret character by character.

**Code:** `app/auth.py`, `app/api/deps.py`, `hash_key` in `app/storage/db.py`.

**Check yourself**
- Why is SHA-256 acceptable for API keys but not for passwords?
- What is the trade-off of the 30-second auth cache?

---

## 9. Multi-tenancy and the noisy neighbour

A tenant is a customer of a shared system: here, a team. Multi-tenancy means
several tenants share the gateway while being isolated from each other.

The classic failure is the noisy neighbour: one tenant's burst consumes shared
capacity and everyone else slows down or fails. Isolation here has three
parts: each team has its own rate-limit bucket, its own budget, and its own
cache scope, so one team cannot be served another team's cached answers.

**Code:** `Gateway.admit`, cache scoping in `CacheManager.plan`.

---

## 10. Rate limiting with a token bucket

Picture a bucket that holds up to `capacity` tokens and is refilled at `rate`
tokens per second. A request takes one token. No token, no request (HTTP 429).

- `capacity` is the allowed burst.
- `rate` is the sustained throughput.

Compare the simplest alternative, a counter per minute. It allows the whole
minute's quota in the first second, and it allows double the limit across a
boundary (the last second of one minute plus the first of the next). The
token bucket has neither problem and stores two numbers per bucket: tokens and
a timestamp. Refill is computed lazily from elapsed time, so nothing runs in
the background.

**Atomicity** is the hard part. The algorithm reads, computes, writes. With
two gateway instances:

```
A reads tokens = 1          B reads tokens = 1
A writes tokens = 0         B writes tokens = 0        both requests allowed: limit broken
```

This is a race condition. Redis executes a Lua script as one indivisible
operation, so the read, computation and write cannot interleave with another
client's. The test `test_redis_lua_bucket_is_atomic_under_concurrency` fires
100 concurrent requests at a bucket of 10 and requires exactly 10 to pass.

Two more decisions:

- The script reads the time from Redis, not from each gateway, so instances
  with slightly different clocks agree.
- A request can be subject to two buckets (its key and its team). They are
  checked in one script, all or nothing, so a request rejected by one bucket
  does not consume a token from the other.

If Redis is unreachable the limiter **fails open** (allows the request): a
limiter outage should not become a total outage. Budgets do the opposite and
fall back to the database, because they guard money.

**Code:** `app/limits/ratelimit.py`, `tests/test_ratelimit.py`.

**Check yourself**
- What do `capacity` and `rate` each control?
- Show the interleaving that breaks a non-atomic bucket.
- Fail open or fail closed for a rate limiter? For a budget? Why different?

---

## 11. Token counting, cost and budgets

Providers bill per token, with different prices for input and output. Cost is

```
(prompt_tokens × input_price + completion_tokens × output_price) / 1,000,000
```

Token counts come from the provider's response. When a provider reports none
(some streams), the gateway estimates at four characters per token and flags
the record as estimated. Prices live in `gateway.yaml` because they change.

A budget check has to be fast, so month-to-date spend per team is a counter in
Redis, incremented atomically after each request. The database remains the
source of truth: the counter is seeded from `SUM(cost)` the first time a team
is seen in a month, using `SET NX` so that two instances seeding at once do
not double count.

"Hard cutoff" needs a precise definition. A request's cost is unknown until it
finishes, so the check is: *admit no new request once recorded spend has
reached the budget*. Requests already in flight complete, so spend can
overshoot by at most their cost. Stricter schemes reserve an estimated cost up
front and settle afterwards; that is listed as future work.

HTTP 402 is used rather than 429, because OpenAI SDKs automatically retry 429
and retrying cannot refill a budget.

**Code:** `app/cost.py`, `app/limits/budget.py`, `Gateway.admit`.

**Check yourself**
- Why keep a counter when the usage table already has the answer?
- By how much can a team exceed its budget, and why?
- What happens to spend counters if Redis is wiped?

---

## 12. Keeping slow work off the request path

Writing a usage row per request would put a database write, and with SQLite a
global write lock, in every request. Instead a request puts its record on an
in-memory queue, and one background task writes batches every half second.

The trade-off is durability: records still in the queue are lost if the
process crashes. Budget enforcement does not depend on those rows, because the
spend counter is updated synchronously. If the queue ever fills, records are
dropped and counted in a metric rather than blocking requests. This is
**load shedding**: under overload, give up the least important work first.

**Code:** `app/storage/usage_writer.py`.

---

## 13. Caching

A cache stores the result of expensive work so that the same work is not done
twice. Three things define a cache:

- **The key.** What counts as "the same request"? Here: a hash of the tenant,
  the route and every field that affects the answer (messages, temperature,
  max tokens, tools, …). Fields that do not (`stream`, `user`) are left out, so
  a streamed and a non-streamed request share an entry.
- **Expiry (TTL).** Answers go stale. Entries live for a configurable time.
- **What is cacheable.** Only successful responses. Never errors, and never
  interrupted streams.

The exact cache is conservative by construction: change one character or one
parameter and it is a different key.

**Code:** `CacheManager.plan` and `.store` in `app/cache/manager.py`.

---

## 14. Embeddings and vector similarity

An embedding model turns text into a list of numbers (a vector) such that
texts with similar meaning land near each other. "Near" is measured by cosine
similarity, the cosine of the angle between two vectors: 1 means same
direction, 0 means unrelated. If vectors are scaled to length 1, cosine
similarity is just the dot product.

To find cached questions similar to a new one, compute its vector and compare
it with stored vectors. With a few thousand vectors, comparing against all of
them is one matrix multiplication and takes a fraction of a millisecond. With
millions you need an approximate nearest neighbour index such as HNSW, which
finds very probably the closest vectors without looking at all of them.

**Code:** `app/cache/embedder.py`, `app/cache/semantic.py`.

---

## 15. Why similarity is not equivalence

This is the core of the semantic cache. Embeddings measure topical closeness.
A cache needs something stricter: *does this new question have the same
correct answer as the cached one?*

```
"What is 2+2?"                 "What is 2+3?"                   nearly identical vectors, different answers
"Is it safe to eat raw eggs?"  "Is it not safe to eat raw eggs?"
"largest planet"               "smallest planet"
```

No threshold fixes this. Set it high enough to separate those pairs and real
paraphrases stop matching. So similarity is used only to nominate candidates,
and separate verification stages decide whether to serve. Full treatment in
`SEMANTIC_CACHE.md`.

**Check yourself**
- Give three pairs of questions that an embedding would consider near-identical but that have different answers.
- Why can a similarity threshold alone not make a semantic cache safe?

---

## 16. Observability: logs, metrics, traces

Three complementary views of a running system:

- **Logs** are discrete events with detail. Good for "what exactly happened to
  this request". Every line carries the request id.
- **Metrics** are numbers aggregated over time. Good for "how is the system
  doing" and for alerts. Cheap, because they are counters, not stored events.
- **Traces** follow one request through its steps (spans) with timings. Good
  for "where did the time go".

**Prometheus** pulls metrics by scraping `/metrics` periodically. Metric types
used here: counters (only go up: requests, tokens, dollars), gauges (go up and
down: in-flight requests, breaker state), and histograms (count observations
into buckets: latencies).

**Why percentiles and not averages.** Latency is not symmetric. If 99 requests
take 100 ms and one takes 10 s, the mean is 199 ms and describes no real
request. p50 (100 ms) tells you the typical experience, p99 tells you how bad
the tail is, and the tail is where timeouts and unhappy users are. Histograms
make percentiles computable after the fact and across instances.

**Cardinality.** Each distinct combination of label values is a separate time
series. Labelling by route, provider or team is fine. Labelling by request id
or user input creates unbounded series and takes Prometheus down. Every label
here comes from a bounded set.

**OpenTelemetry** is the vendor-neutral standard for traces. The code calls
its API everywhere; with no exporter configured that API does nothing and
costs nothing.

**Code:** `app/observability/`, `app/logging_setup.py`,
`observability/grafana/build_dashboard.py`.

**Check yourself**
- A user says "it was slow at 3:14". Which signal do you reach for first, and then?
- Why is p99 more useful than the mean for latency?
- What is label cardinality and how would you blow it up by accident?

---

## 17. Health checks: liveness and readiness

- **Liveness** (`/health`): is the process alive? If not, restart it. It must
  not depend on anything external, or a Redis blip would restart every
  gateway.
- **Readiness** (`/ready`): can this instance serve traffic right now? If not,
  stop routing to it but leave it running.

**Code:** `app/api/ops.py`.

---

## 18. Configuration and twelve-factor basics

Anything that differs between environments (URLs, secrets, tunables) comes
from environment variables, never from code. The same image runs on a laptop
and in the cloud with different variables. Secrets never go in the repository:
`.env` is ignored by git and `.env.example` documents the names.

Topology that is the same everywhere (which providers and routes exist) lives
in a versioned file, `config/gateway.yaml`, which references secrets by
variable name only.

**Code:** `app/settings.py`, `app/config.py`.

---

## 19. Containers and Compose

A container image packages the application with its exact dependencies so it
runs the same everywhere. The `Dockerfile` copies `requirements.txt` and
installs before copying the code, so the slow install layer is reused until
dependencies change. The process runs as a non-root user.

Docker Compose describes several containers and how they connect. Inside the
Compose network, services reach each other by service name
(`redis://redis:6379`). The gateway waits for Redis's health check before
starting.

**Code:** `Dockerfile`, `docker-compose.yml`.

---

## 20. Load testing

Load testing answers: how much traffic can this handle, and what happens to
latency as load rises?

- **Throughput** is requests per second completed.
- **Concurrency** is requests in flight at once.
- For a system that mostly waits, `throughput ≈ concurrency / latency`.

Three lessons from testing this project, all in `LOAD_TESTING.md`:

1. **The load generator can be the bottleneck.** The first version reported 92
   requests per second. Profiling showed the gateway idle and the client at
   100% CPU.
2. **Measure overhead in isolation.** A mock provider that answers instantly
   isolates the gateway's own cost from the provider's latency.
3. **Test the failure modes under load**, not only the happy path: a flaky
   provider, a dead provider, a client over its rate limit.

**Code:** `scripts/loadtest.py`, `config/loadtest.yaml`.
