# Load testing

## Summary

Measured on a small shared machine (2 vCPUs, with the load generator on the
same box), one gateway process:

| Question | Result |
|---|---|
| Gateway overhead per request | p50 1.5 ms, p99 4.4 ms (in-memory state); p50 1.9 ms, p99 5.2 ms (Redis) |
| Throughput, zero-latency upstream | about 1,100–1,250 requests/s, client-limited |
| 100 ms upstream, 100 concurrent | 650–760 requests/s, 100% success |
| Primary provider failing 20% of calls | 100% client success, latency unchanged |
| Primary provider completely down | 100% client success, latency unchanged, provider skipped by the breaker |
| Exact cache at 80% repeated prompts | p50 103.8 ms → 3.7 ms, throughput 4.4× |
| Semantic cache, worst case (every prompt new) | +0.8 ms per request |
| Rate limit under 60× overload | 295 requests admitted, 301 expected |

These numbers describe this machine. Re-run on your own hardware before
quoting any of them; instructions are at the end.

## Environment

- 2 vCPUs (Intel Xeon @ 2.3 GHz), 7 GB RAM, Linux, Python 3.13.
- Gateway: one process, `python -m app`, uvloop.
- Redis 7.0 on the same machine. SQLite for the usage log.
- Load generator: `scripts/loadtest.py`, on the same machine, competing for
  the same two cores. Throughput figures are therefore a lower bound.
- Upstreams are the built-in mock providers from `config/loadtest.yaml`:
  `instant` answers immediately, `upstream` sleeps 90–110 ms per call.

Using mock upstreams is deliberate. A real model's latency (hundreds of
milliseconds to many seconds) would hide the gateway's own behaviour, and the
question here is what the gateway adds.

## Method

```bash
# gateway
GATEWAY_CONFIG_PATH=config/loadtest.yaml GATEWAY_DEFAULT_TEAM_RPM=6000000 \
GATEWAY_LOG_LEVEL=WARNING GATEWAY_REDIS_URL=redis://localhost:6379/1 python -m app

# load
python scripts/loadtest.py --model instant --requests 20000 --concurrency 50
```

`GATEWAY_DEFAULT_TEAM_RPM` is set very high so the rate limiter runs on every
request (the Lua script executes) but never rejects. Every request uses a
unique prompt unless `--repeat-ratio` is given.

## Results

### 1. Gateway overhead

Route `instant` (upstream returns immediately), so the measured latency is the
gateway plus the HTTP round trip from the client.

| State backend | Concurrency | Requests | Throughput | p50 | p95 | p99 |
|---|---|---|---|---|---|---|
| memory | 1 | 3,000 | 604 /s | 1.5 ms | 2.6 ms | 4.4 ms |
| memory | 50 | 20,000 | 1,252 /s | 34.9 ms | 58.0 ms | 71.7 ms |
| Redis | 1 | 3,000 | 483 /s | 1.9 ms | 3.2 ms | 5.2 ms |
| Redis | 50 | 20,000 | 1,115 /s | 38.5 ms | 67.8 ms | 96.0 ms |

- With one request in flight, the full pipeline (auth, routing, rate limit,
  provider call, accounting, usage queue, metrics) costs about 1.5 ms. Redis
  adds about 0.4 ms for the rate-limit script.
- At concurrency 50 latency rises to about 35 ms because the machine is
  CPU-saturated: 50 requests queue for a gateway that processes roughly 1,200
  per second (50 / 1,200 ≈ 40 ms). This is queueing, not per-request cost.
- The gateway process used about 0.6 ms of CPU per request, which puts the
  ceiling for one process on one of these cores near 1,600 requests/s.

Against a model call that takes 500 ms to 30 s, 1.5–2 ms is noise.

### 2. Realistic upstream latency

Route `upstream` (90–110 ms per call), 100 concurrent clients, 10,000 requests.

| State backend | Throughput | Success | p50 | p95 | p99 |
|---|---|---|---|---|---|
| memory | 756 /s | 100% | 115.9 ms | 150.3 ms | 242.7 ms |
| Redis | 652 /s | 100% | 135.2 ms | 206.8 ms | 344.7 ms |

The ideal for 100 clients against a 100 ms upstream is 1,000 requests/s. The
gap is the two cores being shared with the load generator. At 10 concurrent
clients, where nothing is saturated, p50 is 103.8 ms and p99 116.1 ms against
an upstream that takes up to 110 ms.

The usage log kept up: after 33,000 requests the usage table held 33,000 rows
and the Redis spend counter equalled the table's cost sum exactly.

### 3. Failover under load

Route `ha` (`primary` then `backup`, both about 100 ms), 50 concurrent clients,
5,000 requests each.

| Scenario | Client success | p50 | p95 | p99 | Served by |
|---|---|---|---|---|---|
| Primary healthy | 100% | 106.7 ms | 124.6 ms | 212.8 ms | primary 5,000 |
| Primary fails 20% of calls (HTTP 503) | 100% | 105.9 ms | 122.1 ms | 237.9 ms | primary 450, backup 4,550 |
| Primary down (every call 503) | 100% | 106.6 ms | 122.7 ms | 195.3 ms | backup 5,000 |

- **No client saw an error in any scenario.**
- With the primary fully down, latency is indistinguishable from healthy. The
  breaker opened on the fifth failure, about 100 ms into the run. Only the
  requests already in flight at that moment (at most one wave of 50) reached
  the dead provider; every later request skipped it without waiting and was
  recorded as `circuit_open`.
- **A finding worth discussing:** at a 20% failure rate, 4,550 of 5,000
  requests went to the backup, not the 1,000 you might expect. With 50
  concurrent requests, five consecutive failures occur by chance within the
  first few hundred calls (probability 0.2⁵ per window), the breaker opens for
  30 seconds, and everything goes to the backup for longer than the test ran.
  A consecutive-failure breaker treats "20% errors" the same as "down". That
  is safe for clients, but it abandons a provider that still works 80% of the
  time, which matters if the backup is slower or more expensive. The fix is a
  failure-rate threshold over a rolling window with a minimum request volume.
  See `DESIGN_DECISIONS.md`.

### 4. Streaming

Route `upstream`, 100 concurrent clients, 5,000 streamed requests (about eight
chunks each, 5 ms apart).

| Throughput | Success | Time to first chunk p50 / p95 / p99 | Total p50 / p95 / p99 |
|---|---|---|---|
| 498 /s | 100% | 117.9 / 180.6 / 740.7 ms | 164.4 / 251.6 / 825.5 ms |

Streaming costs more CPU per request (one write per chunk), so throughput on a
saturated machine is lower. The p99 tail includes establishing 100 new
connections at the start of the run.

### 5. Exact cache

Route `upstream`, 10 concurrent clients, Redis.

| Prompts | Throughput | p50 | Mean | p99 | Cache |
|---|---|---|---|---|---|
| all unique | 95 /s | 103.8 ms | 104.2 ms | 116.1 ms | 2,000 miss |
| 80% drawn from 20 repeated prompts | 423 /s | 3.7 ms | 23.4 ms | 114.8 ms | 4,839 exact, 1,161 miss |
| 100% repeated | 1,210 /s | 7.2 ms | 8.0 ms | 17.7 ms | 3,000 exact |

A hit costs one Redis `GET` and skips the provider. p99 at 80% repeats is still
about 115 ms because the 1-in-5 misses pay full price: caching moves the
median, not the tail.

### 6. Semantic cache overhead (worst case)

Route `instant`, built-in embedder, every prompt unique, so each request
embeds, searches a full 2,000-entry namespace, finds nothing, calls the
provider, and inserts.

| Configuration | Concurrency | Throughput | p50 | p99 |
|---|---|---|---|---|
| exact cache only | 1 | 422 /s | 2.1 ms | 5.1 ms |
| exact + semantic | 1 | 325 /s | 2.9 ms | 6.5 ms |
| exact cache only | 50 | 914 /s | 47.7 ms | 139.0 ms |
| exact + semantic | 50 | 652 /s | 71.4 ms | 145.5 ms |

The semantic layer adds about 0.8 ms per request. Component costs on this
machine: embedding about 40 µs, guard check about 50 µs, the 2,000 × 512
similarity product about 240 µs. This is with the built-in embedder; a real
embedding model adds a network round trip per cache miss (typically a few
milliseconds to a local Ollama), which is the price of real paraphrase
matching.

### 7. Rate limiting accuracy

A team limited to 1,200 requests/minute (20 per second) with a burst of 100,
hit by 20 clients at about 1,200 requests/s for 10 seconds, Redis backend.

| Sent | Admitted (200) | Rejected (429) | Expected admitted |
|---|---|---|---|
| 12,000 | 295 | 11,705 | 100 + 20 × 10.05 s ≈ 301 |

The limiter held to within 2% under sixty-fold overload, and rejections are
cheap.

## Three things the load testing changed

1. **The load generator was the bottleneck.** The first run reported 92
   requests/s with multi-second latencies. Measuring CPU time showed the
   gateway nearly idle and the client pinned at 100%: a single shared `httpx`
   connection pool with 200 connections spends its time on pool bookkeeping.
   Giving each worker its own client raised measured throughput about eight
   times with no gateway change. Always check which side is saturated before
   believing a benchmark.
2. **FastAPI ran the dependencies in a thread pool.** `def` dependencies are
   executed in worker threads. They are now `async def`.
3. **Offloading to a thread made the embedder slower.** The hash embedder takes
   40 µs; `asyncio.to_thread` costs about 180 µs. It now runs inline, and the
   semantic search does one pass instead of two. Semantic overhead fell from
   1.5 ms to 0.8 ms.

Also found and fixed: the default Redis client pool raised
`Too many connections` at 200 concurrent requests. It is now a blocking pool
that queues briefly instead of failing.

## Reproducing on your machine

```bash
# terminal 1 (Windows cmd: use `set NAME=value` on separate lines)
GATEWAY_CONFIG_PATH=config/loadtest.yaml GATEWAY_DEFAULT_TEAM_RPM=6000000 \
GATEWAY_LOG_LEVEL=WARNING GATEWAY_CACHE_ENABLED=false python -m app

# terminal 2
python scripts/loadtest.py --model instant  --requests 3000  --concurrency 1
python scripts/loadtest.py --model instant  --requests 20000 --concurrency 50
python scripts/loadtest.py --model upstream --requests 10000 --concurrency 100
python scripts/loadtest.py --model upstream --requests 5000  --concurrency 100 --stream

# failover: break the primary, then run
curl -X PUT http://localhost:8000/admin/providers/primary/fault -H "Authorization: Bearer admin-dev-local" -H "Content-Type: application/json" -d "{\"mode\": \"flaky\", \"fail_rate\": 0.2}"
python scripts/loadtest.py --model ha --requests 5000 --concurrency 50
```

`--json file.json` saves each summary. Add `GATEWAY_REDIS_URL=redis://localhost:6379/0`
to test the Redis backend, and `GATEWAY_CACHE_ENABLED=true` with
`--repeat-ratio 0.8` for the cache runs.

For numbers worth publishing: run the load generator on a different machine
(or at least pin it to different cores), state the hardware, and include one
run through a real model so the overhead is shown in proportion. On Windows
the gateway runs without uvloop, so expect lower throughput than on Linux or
in Docker.
