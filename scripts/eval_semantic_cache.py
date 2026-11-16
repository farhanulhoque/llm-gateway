"""Measure the semantic cache's verification pipeline on labelled query pairs.

For every pair (A, B) in eval/semantic_pairs.jsonl this asks: "A's answer is in
the cache; a request for B arrives - would the cache serve A's answer?" and
compares the decision with the human label.

  false serve = the pair is labelled DIFFERENT but the cache would serve it
                (a wrong answer reaching a user - the number that must be ~0)
  recall      = fraction of SAME pairs that are served (the benefit)

It reports each stage cumulatively so you can see what every layer buys:
  threshold only  ->  + critical-token guard  ->  + LLM judge

Offline (built-in lexical embedder, no judge):
    python scripts/eval_semantic_cache.py

Through a running gateway, with a real embedding model and an LLM judge:
    python scripts/eval_semantic_cache.py --gateway http://localhost:8000 \\
        --key sk-gw-dev-local --embed-model embed --judge-model judge
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter
from pathlib import Path

import httpx
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.cache import guard  # noqa: E402
from app.cache.embedder import hash_embed  # noqa: E402
from app.cache.manager import JUDGE_SYSTEM_PROMPT, parse_verdict  # noqa: E402


async def embed_all(texts: list[str], args: argparse.Namespace, client: httpx.AsyncClient | None) -> dict[str, np.ndarray]:
    if not args.embed_model:
        return {t: hash_embed(t) for t in texts}
    assert client is not None
    out: dict[str, np.ndarray] = {}
    for start in range(0, len(texts), 32):
        batch = texts[start : start + 32]
        resp = await client.post("/v1/embeddings", json={"model": args.embed_model, "input": batch})
        resp.raise_for_status()
        for text, item in zip(batch, resp.json()["data"]):
            vector = np.asarray(item["embedding"], dtype=np.float32)
            out[text] = vector / (np.linalg.norm(vector) or 1.0)
    return out


async def judge(a: str, b: str, args: argparse.Namespace, client: httpx.AsyncClient) -> bool:
    body = {
        "model": args.judge_model, "temperature": 0, "max_tokens": 8,
        "messages": [
            {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
            {"role": "user", "content": f"Request A:\n<<<\n{a}\n>>>\n\nRequest B:\n<<<\n{b}\n>>>\n\n"
                                        "Answer with one word: SAME or DIFFERENT."},
        ],
    }
    # bypass the response cache so every verdict is a real model call
    resp = await client.post("/v1/chat/completions", json=body, headers={"x-gateway-cache": "bypass"})
    if resp.status_code != 200:
        return False  # fail closed, exactly like the gateway
    return parse_verdict(resp.json()["choices"][0]["message"]["content"] or "")


def report(name: str, served: list[bool], labels: list[str], categories: list[str]) -> dict[str, float]:
    same_total = labels.count("same")
    diff_total = labels.count("different")
    true_serves = sum(s and l == "same" for s, l in zip(served, labels))
    false_serves = sum(s and l == "different" for s, l in zip(served, labels))
    total_served = true_serves + false_serves
    precision = true_serves / total_served if total_served else 1.0
    leaked = Counter(c for s, l, c in zip(served, labels, categories) if s and l == "different")
    print(
        f"  {name:<28} recall {true_serves:>2}/{same_total} = {true_serves / same_total:6.1%}   "
        f"false serves {false_serves:>2}/{diff_total} = {false_serves / diff_total:6.1%}   "
        f"precision {precision:6.1%}"
        + (f"   leaked: {dict(leaked)}" if leaked else "")
    )
    return {"recall": true_serves / same_total, "false_serve_rate": false_serves / diff_total, "precision": precision}


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pairs", default=str(Path(__file__).resolve().parent.parent / "eval" / "semantic_pairs.jsonl"))
    parser.add_argument("--thresholds", default="0.5,0.6,0.7,0.8,0.9")
    parser.add_argument("--gateway", default="", help="gateway base URL (needed for --embed-model / --judge-model)")
    parser.add_argument("--key", default="sk-gw-dev-local")
    parser.add_argument("--embed-model", default="", help="embedding route, e.g. 'embed' (default: built-in hash embedder)")
    parser.add_argument("--judge-model", default="", help="chat route used as judge, e.g. 'judge'")
    parser.add_argument("--json", default="", help="write results to this JSON file")
    args = parser.parse_args()

    pairs = [json.loads(line) for line in Path(args.pairs).read_text(encoding="utf-8").splitlines() if line.strip()]
    labels = [p["label"] for p in pairs]
    categories = [p["category"] for p in pairs]

    client = None
    if args.embed_model or args.judge_model:
        if not args.gateway:
            parser.error("--gateway is required with --embed-model / --judge-model")
        client = httpx.AsyncClient(base_url=args.gateway, headers={"Authorization": f"Bearer {args.key}"}, timeout=180)

    vectors = await embed_all(sorted({t for p in pairs for t in (p["a"], p["b"])}), args, client)
    sims = [float(vectors[p["a"]] @ vectors[p["b"]]) for p in pairs]
    guard_ok = [guard.check(p["b"], p["a"])[0] for p in pairs]

    print(f"\n{len(pairs)} pairs: {labels.count('same')} SAME, {labels.count('different')} DIFFERENT")
    print(f"embedder: {args.embed_model or 'hash (built-in, lexical)'}   judge: {args.judge_model or 'none'}\n")

    judge_cache: dict[int, bool] = {}
    results: dict[str, dict[str, dict[str, float]]] = {}
    for threshold in [float(t) for t in args.thresholds.split(",")]:
        print(f"similarity threshold {threshold:.2f}")
        above = [s >= threshold for s in sims]
        row = {"threshold_only": report("threshold only", above, labels, categories)}
        guarded = [a and g for a, g in zip(above, guard_ok)]
        row["with_guard"] = report("+ critical-token guard", guarded, labels, categories)
        if args.judge_model:
            assert client is not None
            for i, passed in enumerate(guarded):
                if passed and i not in judge_cache:
                    judge_cache[i] = await judge(pairs[i]["a"], pairs[i]["b"], args, client)
            judged = [g and judge_cache.get(i, False) for i, g in enumerate(guarded)]
            row["with_guard_and_judge"] = report("+ LLM judge", judged, labels, categories)
        results[f"{threshold:.2f}"] = row
        print()

    rejected_by_guard = Counter(
        guard.check(p["b"], p["a"])[1] for p in pairs if p["label"] == "same" and not guard.check(p["b"], p["a"])[0]
    )
    print(f"guard verdicts on SAME pairs (recall cost of the guard): {dict(rejected_by_guard) or 'none rejected'}")
    if args.judge_model:
        print(f"judge calls made: {len(judge_cache)}")
    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=2))
    if client:
        await client.aclose()


if __name__ == "__main__":
    asyncio.run(main())
