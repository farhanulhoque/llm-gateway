"""Minimal async load generator for the gateway. No extra tools required.

Examples
  python scripts/loadtest.py --requests 5000 --concurrency 100
  python scripts/loadtest.py --model demo-failover --requests 3000 --concurrency 50
  python scripts/loadtest.py --stream --requests 1000 --concurrency 50
  python scripts/loadtest.py --repeat-ratio 0.8 --requests 5000      # 80% repeated prompts -> cache hits

Note: the generator itself is single-process Python. At very high concurrency
it becomes the bottleneck before the gateway does; treat throughput numbers as
a lower bound and run it from a different machine for serious benchmarks.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import statistics
import time
import uuid
from collections import Counter

import httpx


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(pct / 100 * len(ordered) + 0.5) - 1))
    return ordered[index]


async def one_request(client: httpx.AsyncClient, args: argparse.Namespace, index: int, pool: list[str]) -> dict:
    prompt = (
        random.choice(pool)
        if random.random() < args.repeat_ratio
        else f"load test request {index} {uuid.uuid4().hex}"
    )
    body = {"model": args.model, "messages": [{"role": "user", "content": prompt}], "stream": args.stream}
    started = time.perf_counter()
    ttfb = None
    try:
        if args.stream:
            async with client.stream("POST", "/v1/chat/completions", json=body) as resp:
                async for line in resp.aiter_lines():
                    if ttfb is None and line.startswith("data:"):
                        ttfb = time.perf_counter() - started
                status, headers = resp.status_code, resp.headers
        else:
            resp = await client.post("/v1/chat/completions", json=body)
            status, headers = resp.status_code, resp.headers
    except httpx.HTTPError as exc:
        return {"status": f"client_error:{type(exc).__name__}", "latency": time.perf_counter() - started}
    return {
        "status": status,
        "latency": time.perf_counter() - started,
        "ttfb": ttfb,
        "provider": headers.get("x-gateway-provider", "-"),
        "cache": headers.get("x-gateway-cache", "-"),
        "attempts": int(headers.get("x-gateway-attempts", "0") or 0),
    }


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--key", default="sk-gw-dev-local")
    parser.add_argument("--model", default="mock")
    parser.add_argument("--requests", type=int, default=2000)
    parser.add_argument("--concurrency", type=int, default=50)
    parser.add_argument("--stream", action="store_true")
    parser.add_argument("--repeat-ratio", type=float, default=0.0, help="fraction of requests reusing one of 20 prompts")
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--json", default="", help="write the summary to this file")
    args = parser.parse_args()

    pool = [f"repeated prompt number {i}" for i in range(20)]
    results: list[dict] = []
    counter = iter(range(args.requests))

    async def worker() -> None:
        # One client (= one keep-alive connection) per worker. A single shared
        # pool with hundreds of connections makes the *client* the bottleneck:
        # httpx's pool bookkeeping grows with the number of connections.
        async with httpx.AsyncClient(
            base_url=args.url, headers={"Authorization": f"Bearer {args.key}"}, timeout=args.timeout,
            limits=httpx.Limits(max_connections=1, max_keepalive_connections=1),
        ) as client:
            for index in counter:                    # workers share one iterator
                results.append(await one_request(client, args, index, pool))

    started = time.perf_counter()
    await asyncio.gather(*(worker() for _ in range(args.concurrency)))
    elapsed = time.perf_counter() - started

    ok = [r for r in results if r["status"] == 200]
    latencies = [r["latency"] * 1000 for r in ok]
    ttfbs = [r["ttfb"] * 1000 for r in ok if r.get("ttfb") is not None]
    summary = {
        "model": args.model, "stream": args.stream, "requests": len(results), "concurrency": args.concurrency,
        "duration_s": round(elapsed, 2), "throughput_rps": round(len(results) / elapsed, 1),
        "success_rate": round(len(ok) / len(results), 4) if results else 0,
        "status": dict(Counter(str(r["status"]) for r in results)),
        "latency_ms": {
            "mean": round(statistics.fmean(latencies), 1) if latencies else 0,
            **{f"p{p}": round(percentile(latencies, p), 1) for p in (50, 90, 95, 99)},
            "max": round(max(latencies), 1) if latencies else 0,
        },
        "providers": dict(Counter(r["provider"] for r in ok)),
        "cache": dict(Counter(r["cache"] for r in ok)),
        "failed_over": sum(1 for r in ok if r["attempts"] > 1),
    }
    if ttfbs:
        summary["ttfb_ms"] = {f"p{p}": round(percentile(ttfbs, p), 1) for p in (50, 95, 99)}

    print(f"\n  model={args.model} stream={args.stream} requests={len(results)} concurrency={args.concurrency}")
    print(f"  duration      {summary['duration_s']} s")
    print(f"  throughput    {summary['throughput_rps']} req/s")
    print(f"  success rate  {summary['success_rate']:.2%}   status codes: {summary['status']}")
    lat = summary["latency_ms"]
    print(f"  latency (ms)  mean {lat['mean']}  p50 {lat['p50']}  p90 {lat['p90']}  p95 {lat['p95']}  p99 {lat['p99']}  max {lat['max']}")
    if ttfbs:
        t = summary["ttfb_ms"]
        print(f"  ttfb (ms)     p50 {t['p50']}  p95 {t['p95']}  p99 {t['p99']}")
    print(f"  providers     {summary['providers']}")
    print(f"  cache         {summary['cache']}")
    print(f"  failed over   {summary['failed_over']} requests served by a fallback target\n")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(summary, fh, indent=2)


if __name__ == "__main__":
    asyncio.run(main())
