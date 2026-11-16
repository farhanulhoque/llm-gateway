"""Guided tour of the gateway's features against a running instance.

    1. start the gateway:   python -m app
    2. in another terminal: python scripts/demo.py

Uses only the built-in mock providers, so it needs no model, GPU or API key.
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid

import httpx

BYPASS = {"x-gateway-cache": "bypass"}


def title(text: str) -> None:
    print(f"\n=== {text} ===")


def show(resp: httpx.Response, note: str = "") -> None:
    interesting = {
        k.replace("x-gateway-", ""): v for k, v in resp.headers.items()
        if k.startswith("x-gateway-") and k != "x-gateway-request-id"
    }
    body = resp.json()
    if resp.status_code == 200:
        detail = body["choices"][0]["message"]["content"][:70]
    else:
        detail = f"{body['error']['code']}: {body['error']['message'][:90]}"
    print(f"  HTTP {resp.status_code}  {interesting}  {note}\n      -> {detail}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--key", default="sk-gw-dev-local")
    parser.add_argument("--admin-key", default="admin-dev-local")
    args = parser.parse_args()

    api = httpx.Client(base_url=args.url, headers={"Authorization": f"Bearer {args.key}"}, timeout=30)
    admin = httpx.Client(base_url=args.url, headers={"Authorization": f"Bearer {args.admin_key}"}, timeout=30)
    run = uuid.uuid4().hex[:6]     # makes prompts and team names unique per run

    def chat(content: str, model: str = "mock", client: httpx.Client = api, headers: dict | None = None, **extra):
        body = {"model": model, "messages": [{"role": "user", "content": content}], **extra}
        return client.post("/v1/chat/completions", json=body, headers=headers or {})

    try:
        api.get("/health").raise_for_status()
    except httpx.HTTPError:
        sys.exit(f"Gateway not reachable at {args.url}. Start it first:  python -m app")

    title("1. OpenAI-compatible chat")
    show(chat(f"Hello gateway ({run})"))

    title("2. Streaming (server-sent events)")
    print("  ", end="")
    with api.stream("POST", "/v1/chat/completions", headers=BYPASS, json={
        "model": "mock", "stream": True,
        "messages": [{"role": "user", "content": "these words arrive one chunk at a time"}],
    }) as resp:
        for line in resp.iter_lines():
            if line.startswith("data:") and line != "data: [DONE]":
                choices = json.loads(line[5:])["choices"]
                if choices:
                    print(choices[0]["delta"].get("content", ""), end="", flush=True)
    print()

    title("3. Failover and circuit breaker")
    admin.post("/admin/providers/flaky/breaker/reset")
    admin.put("/admin/providers/flaky/fault", json={"mode": "none"})
    show(chat("healthy primary", "demo-failover", headers=BYPASS), "(primary healthy)")
    print("  ... breaking the primary provider (HTTP 503 on every call)")
    admin.put("/admin/providers/flaky/fault", json={"mode": "error", "status": 503})
    for i in range(5):
        show(chat(f"request {i} during outage", "demo-failover", headers=BYPASS), "(failed over: 2 attempts)")
    states = {p["name"]: p.get("circuit") for p in admin.get("/admin/providers").json()["data"]}
    print(f"  circuit states now: {states}")
    show(chat("after the breaker opened", "demo-failover", headers=BYPASS), "(primary skipped instantly, not retried)")
    admin.put("/admin/providers/flaky/fault", json={"mode": "none"})
    admin.post("/admin/providers/flaky/breaker/reset")

    title("4. Per-team rate limiting (token bucket: burst 5, refill 1/sec)")
    team = f"demo-limited-{run}"
    admin.post("/admin/teams", json={"name": team, "rpm": 60, "burst": 5}).raise_for_status()
    key = admin.post("/admin/keys", json={"team": team}).json()["key"]
    limited = httpx.Client(base_url=args.url, headers={"Authorization": f"Bearer {key}"}, timeout=30)
    codes = [chat(f"burst {i}", client=limited, headers=BYPASS).status_code for i in range(8)]
    print(f"  8 rapid requests -> {codes}")
    last = chat("one more", client=limited, headers=BYPASS)
    print(f"  Retry-After: {last.headers.get('retry-after')}s   (other teams are unaffected: "
          f"HTTP {chat('other team', headers=BYPASS).status_code})")

    title("5. Per-team budget with hard cutoff")
    team = f"demo-budget-{run}"
    admin.post("/admin/teams", json={"name": team, "monthly_budget_usd": 0.0001}).raise_for_status()
    key = admin.post("/admin/keys", json={"team": team}).json()["key"]
    capped = httpx.Client(base_url=args.url, headers={"Authorization": f"Bearer {key}"}, timeout=30)
    for i in range(8):
        resp = chat(f"budget request number {i}", client=capped, headers=BYPASS)
        if resp.status_code != 200:
            show(resp, f"(request {i + 1})")
            break
        print(f"  request {i + 1}: HTTP 200")
    spend = next(t for t in admin.get("/admin/teams").json()["data"] if t["name"] == team)
    print(f"  spend ${spend['spend_this_month_usd']:.6f} of ${spend['monthly_budget_usd']} budget")

    title("6. Response cache: exact, semantic, and verification")
    cache = admin.get("/admin/cache").json()
    question = f"What is the capital of France? (run {run})"
    show(chat(question), "(first time)")
    show(chat(question), "(identical request)")
    if cache["semantic"]["enabled"]:
        show(chat(f"Tell me the capital of France (run {run})"), "(paraphrase)")
        show(chat(f"What is the capital of Germany? (run {run})"), "(similar wording, different answer)")
        safe = f"Is it safe to eat raw eggs? (run {run})"
        show(chat(safe), "(first time)")
        show(chat(safe.replace("Is it safe", "Is it not safe")), "(one word added: guard must refuse the cached answer)")
    else:
        print("  semantic cache is disabled (set GATEWAY_SEMANTIC_CACHE_ENABLED=true to see it)")

    title("7. Usage and cost accounting")
    report = admin.get("/admin/usage").json()
    print(f"  this month: {report['total_requests']} requests, ${report['total_cost_usd']:.6f}")
    for row in report["data"][:8]:
        print(f"    team={row['team']:<22} {row['provider']}/{row['model']:<8} cache={row['cache']:<8} "
              f"requests={row['requests']:<4} cost=${row['cost_usd']:.6f}")
    print("\nMetrics: /metrics   API docs: /docs   Next: docs/GETTING_STARTED.md\n")


if __name__ == "__main__":
    main()
