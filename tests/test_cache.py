"""Exact cache and verified semantic cache through the full pipeline."""
from tests.conftest import ADMIN, AUTH, chat_body, parse_sse, running_gateway

SEMANTIC = dict(cache_enabled=True, semantic_cache_enabled=True, semantic_embedder="hash", semantic_threshold=0.8)


async def post(client, content, headers=AUTH, **extra):
    return await client.post("/v1/chat/completions", json=chat_body(content, **extra), headers=headers)


# ----------------------------------------------------------------- exact layer
async def test_exact_hit_skips_the_provider(tmp_path):
    async with running_gateway(tmp_path, cache_enabled=True) as (client, gw):
        first = await post(client, "cache me")
        second = await post(client, "cache me")
        assert first.headers["x-gateway-cache"] == "miss"
        assert second.headers["x-gateway-cache"] == "exact"
        assert second.json()["choices"] == first.json()["choices"]
        assert gw.registry.get("mock").calls == 1
        report = (await client.get("/admin/usage", headers=ADMIN)).json()
        by_cache = {row["cache"]: row for row in report["data"]}
        assert by_cache["exact"]["cost_usd"] == 0 and by_cache["miss"]["cost_usd"] > 0


async def test_any_parameter_change_is_a_different_key(tmp_path):
    async with running_gateway(tmp_path, cache_enabled=True) as (client, _):
        await post(client, "q")
        assert (await post(client, "q", temperature=0.2)).headers["x-gateway-cache"] == "miss"
        assert (await post(client, "q", max_tokens=5)).headers["x-gateway-cache"] == "miss"
        assert (await post(client, "q", model="ha")).headers["x-gateway-cache"] == "miss"
        assert (await post(client, "q", user="someone-else")).headers["x-gateway-cache"] == "exact"   # `user` is ignored


async def test_client_can_bypass(tmp_path):
    async with running_gateway(tmp_path, cache_enabled=True) as (client, gw):
        await post(client, "q")
        resp = await client.post("/v1/chat/completions", json=chat_body("q"), headers={**AUTH, "x-gateway-cache": "bypass"})
        assert resp.headers["x-gateway-cache"] == "bypass"
        assert gw.registry.get("mock").calls == 2


async def test_cache_is_isolated_per_team(tmp_path):
    async with running_gateway(tmp_path, cache_enabled=True) as (client, _):
        await client.post("/admin/teams", json={"name": "other"}, headers=ADMIN)
        other = (await client.post("/admin/keys", json={"team": "other"}, headers=ADMIN)).json()["key"]
        await post(client, "secret question")
        resp = await post(client, "secret question", headers={"Authorization": f"Bearer {other}"})
        assert resp.headers["x-gateway-cache"] == "miss"


async def test_errors_are_never_cached(tmp_path):
    async with running_gateway(tmp_path, cache_enabled=True) as (client, gw):
        gw.registry.get("flaky").set_fault(mode="error", status=500)
        assert (await post(client, "q", model="solo")).status_code == 502
        gw.registry.get("flaky").set_fault(mode="none")
        gw.executor.breaker("flaky").reset()
        ok = await post(client, "q", model="solo")
        assert ok.status_code == 200 and ok.headers["x-gateway-cache"] == "miss"


async def test_stream_is_cached_and_replayed_as_a_stream(tmp_path):
    async with running_gateway(tmp_path, cache_enabled=True) as (client, gw):
        first = await post(client, "stream then cache", stream=True)
        await gw.drain()                                    # cache write happens after the stream ends
        second = await post(client, "stream then cache", stream=True)
        assert second.headers["x-gateway-cache"] == "exact"
        assert second.headers["content-type"].startswith("text/event-stream")

        def text(resp):
            return "".join(e["choices"][0]["delta"].get("content") or "" for e in parse_sse(resp.text)[:-1] if e["choices"])

        assert text(second) == text(first) and parse_sse(second.text)[-1] == "[DONE]"
        third = await post(client, "stream then cache")     # the non-streaming form shares the entry
        assert third.headers["x-gateway-cache"] == "exact"
        assert third.json()["choices"][0]["message"]["content"] == text(first)


async def test_interrupted_stream_is_not_cached(tmp_path):
    async with running_gateway(tmp_path, cache_enabled=True) as (client, gw):
        gw.registry.get("flaky").set_fault(mode="midstream", fail_after_chunks=1)
        await post(client, "a b c d", model="solo", stream=True)
        await gw.drain()
        gw.registry.get("flaky").set_fault(mode="none")
        assert (await post(client, "a b c d", model="solo")).headers["x-gateway-cache"] == "miss"


# ----------------------------------------------------------------- semantic layer
async def test_semantic_hit_on_paraphrase_then_promoted_to_exact(tmp_path):
    async with running_gateway(tmp_path, **SEMANTIC) as (client, gw):
        original = await post(client, "What is the capital of France?")
        paraphrase = await post(client, "Tell me the capital of France")
        assert paraphrase.headers["x-gateway-cache"] == "semantic"
        assert float(paraphrase.headers["x-gateway-similarity"]) >= 0.8
        assert paraphrase.json()["choices"] == original.json()["choices"]
        assert gw.registry.get("mock").calls == 1
        again = await post(client, "Tell me the capital of France")
        assert again.headers["x-gateway-cache"] == "exact"          # verified once, exact afterwards


async def test_guard_blocks_similar_query_with_different_answer(tmp_path):
    async with running_gateway(tmp_path, **SEMANTIC) as (client, gw):
        await post(client, "Is it safe to eat raw eggs?")
        near_miss = await post(client, "Is it not safe to eat raw eggs?")   # similarity ~0.9
        assert near_miss.headers["x-gateway-cache"] == "miss"
        assert "not safe" in near_miss.json()["choices"][0]["message"]["content"]
        assert gw.registry.get("mock").calls == 2


async def test_semantic_match_requires_identical_context(tmp_path):
    async with running_gateway(tmp_path, **SEMANTIC) as (client, _):
        def body(system, question):
            return {"model": "mock", "messages": [{"role": "system", "content": system}, {"role": "user", "content": question}]}

        await client.post("/v1/chat/completions", json=body("Answer in French.", "What is the capital of France?"), headers=AUTH)
        other_system = await client.post(
            "/v1/chat/completions", json=body("Answer in German.", "Tell me the capital of France"), headers=AUTH
        )
        assert other_system.headers["x-gateway-cache"] == "miss"
        same_system = await client.post(
            "/v1/chat/completions", json=body("Answer in French.", "Tell me the capital of France"), headers=AUTH
        )
        assert same_system.headers["x-gateway-cache"] == "semantic"


async def test_semantic_cache_is_isolated_per_team(tmp_path):
    async with running_gateway(tmp_path, **SEMANTIC) as (client, _):
        await client.post("/admin/teams", json={"name": "other"}, headers=ADMIN)
        other = (await client.post("/admin/keys", json={"team": "other"}, headers=ADMIN)).json()["key"]
        await post(client, "What is the capital of France?")
        resp = await post(client, "Tell me the capital of France", headers={"Authorization": f"Bearer {other}"})
        assert resp.headers["x-gateway-cache"] == "miss"


def scripted_judge(gw, verdict):
    calls = []

    def responder(model, req):
        calls.append(req.messages[-1].content)
        return verdict

    gw.registry.get("backup").responder = responder      # the "judge" route points at backup
    return calls


async def test_judge_approval_is_required_and_charged(tmp_path):
    async with running_gateway(tmp_path, **SEMANTIC, semantic_judge_model="judge") as (client, gw):
        calls = scripted_judge(gw, "SAME")
        await post(client, "What is the capital of France?")
        resp = await post(client, "Tell me the capital of France")
        assert resp.headers["x-gateway-cache"] == "semantic"
        assert len(calls) == 1
        assert "What is the capital of France?" in calls[0] and "Tell me the capital of France" in calls[0]
        report = (await client.get("/admin/usage", headers=ADMIN)).json()
        semantic_row = next(r for r in report["data"] if r["cache"] == "semantic")
        assert semantic_row["cost_usd"] > 0                  # the judge call is accounted for
        await post(client, "Tell me the capital of France")
        assert len(calls) == 1                               # exact hit now: no second judge call


async def test_judge_rejection_forces_a_real_answer(tmp_path):
    async with running_gateway(tmp_path, **SEMANTIC, semantic_judge_model="judge") as (client, gw):
        scripted_judge(gw, "DIFFERENT")
        await post(client, "What is the capital of France?")
        resp = await post(client, "Tell me the capital of France")
        assert resp.headers["x-gateway-cache"] == "miss"
        assert gw.registry.get("mock").calls == 2


async def test_judge_failure_or_garbage_fails_closed(tmp_path):
    async with running_gateway(tmp_path, **SEMANTIC, semantic_judge_model="judge") as (client, gw):
        scripted_judge(gw, "Sure! These look pretty similar to me.")
        await post(client, "What is the capital of France?")
        assert (await post(client, "Tell me the capital of France")).headers["x-gateway-cache"] == "miss"

        def broken(model, req):
            raise RuntimeError("judge exploded")

        gw.registry.get("backup").responder = broken
        await post(client, "How do I install Docker on Ubuntu?")
        resp = await post(client, "How can I install Docker on Ubuntu?")
        assert resp.status_code == 200 and resp.headers["x-gateway-cache"] == "miss"


async def test_guard_runs_before_the_judge_so_obvious_misses_are_free(tmp_path):
    async with running_gateway(tmp_path, **SEMANTIC, semantic_judge_model="judge") as (client, gw):
        calls = scripted_judge(gw, "SAME")
        await post(client, "Is it safe to eat raw eggs?")
        resp = await post(client, "Is it not safe to eat raw eggs?")
        assert resp.headers["x-gateway-cache"] == "miss" and calls == []


async def test_cache_admin_stats_and_clear(tmp_path):
    async with running_gateway(tmp_path, **SEMANTIC) as (client, _):
        await post(client, "What is the capital of France?")
        stats = (await client.get("/admin/cache", headers=ADMIN)).json()
        assert stats["semantic"]["entries"] == 1 and stats["semantic"]["embedder"] == "hash"
        cleared = (await client.delete("/admin/cache", headers=ADMIN)).json()
        assert cleared == {"exact_removed": 1, "semantic_removed": 1}
        assert (await post(client, "What is the capital of France?")).headers["x-gateway-cache"] == "miss"
