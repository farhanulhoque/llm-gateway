"""Teams, keys, cost accounting and budget cutoffs."""
import pytest

from tests.conftest import ADMIN, AUTH, chat_body, running_gateway


async def test_admin_requires_admin_key(gw_client):
    client, _ = gw_client
    assert (await client.get("/admin/teams")).status_code == 401
    assert (await client.get("/admin/teams", headers=AUTH)).status_code == 401   # a normal key is not enough
    assert (await client.get("/admin/teams", headers=ADMIN)).status_code == 200


async def test_key_lifecycle_create_use_revoke(gw_client):
    client, _ = gw_client
    assert (await client.post("/admin/teams", json={"name": "research"}, headers=ADMIN)).status_code == 201
    assert (await client.post("/admin/teams", json={"name": "research"}, headers=ADMIN)).status_code == 409
    created = (await client.post("/admin/keys", json={"team": "research", "name": "ci"}, headers=ADMIN)).json()
    secret = created["key"]
    assert secret.startswith("sk-gw-")
    headers = {"Authorization": f"Bearer {secret}"}
    assert (await client.post("/v1/chat/completions", json=chat_body(), headers=headers)).status_code == 200

    listed = (await client.get("/admin/keys?team=research", headers=ADMIN)).json()["data"]
    assert len(listed) == 1 and "key" not in listed[0] and secret not in str(listed)   # secret shown only once

    assert (await client.delete(f"/admin/keys/{created['id']}", headers=ADMIN)).status_code == 200
    assert (await client.post("/v1/chat/completions", json=chat_body(), headers=headers)).status_code == 401


async def test_only_the_hash_of_a_key_is_stored(gw_client):
    client, gw = gw_client
    await client.post("/admin/teams", json={"name": "t"}, headers=ADMIN)
    secret = (await client.post("/admin/keys", json={"team": "t"}, headers=ADMIN)).json()["key"]
    keys = await gw.db.list_keys()
    assert all(secret not in (k.key_hash, k.prefix, k.name) for k in keys)
    assert all(len(k.key_hash) == 64 for k in keys)


async def test_cost_is_computed_from_tokens_and_pricing(gw_client):
    client, gw = gw_client
    resp = await client.post("/v1/chat/completions", json=chat_body("price me"), headers=AUTH)
    usage = resp.json()["usage"]
    expected = usage["total_tokens"] * 1000.0 / 1_000_000       # mock/m1: $1000 per 1M both ways
    report = (await client.get("/admin/usage", headers=ADMIN)).json()
    assert report["total_cost_usd"] == pytest.approx(expected)
    row = report["data"][0]
    assert (row["provider"], row["model"], row["team"]) == ("mock", "m1", "default")
    assert row["prompt_tokens"] == usage["prompt_tokens"]


async def test_budget_hard_cutoff_and_isolation(gw_client):
    client, _ = gw_client
    await client.post("/admin/teams", json={"name": "capped", "monthly_budget_usd": 0.03}, headers=ADMIN)
    key = (await client.post("/admin/keys", json={"team": "capped"}, headers=ADMIN)).json()["key"]
    headers = {"Authorization": f"Bearer {key}"}

    codes = []
    for i in range(10):
        codes.append((await client.post("/v1/chat/completions", json=chat_body(f"request number {i}"), headers=headers)).status_code)
    assert codes[0] == 200 and codes[-1] == 402
    first_reject = codes.index(402)
    assert all(c == 402 for c in codes[first_reject:])              # once cut off, stays cut off

    rejected = await client.post("/v1/chat/completions", json=chat_body(), headers=headers)
    assert rejected.json()["error"]["code"] == "budget_exceeded"

    # other teams keep working
    assert (await client.post("/v1/chat/completions", json=chat_body(), headers=AUTH)).status_code == 200

    # raising the budget takes effect immediately
    await client.patch("/admin/teams/capped", json={"monthly_budget_usd": 1000}, headers=ADMIN)
    assert (await client.post("/v1/chat/completions", json=chat_body(), headers=headers)).status_code == 200


async def test_spend_survives_restart(tmp_path):
    """The counter is rebuilt from the usage table when the process starts."""
    async with running_gateway(tmp_path) as (client, gw):
        await client.post("/v1/chat/completions", json=chat_body("persist me"), headers=AUTH)
        team = await gw.db.get_team("default")
        before = await gw.spend.get(team.id)
        assert before > 0
    async with running_gateway(tmp_path) as (client, gw):        # same database file, fresh memory
        team = await gw.db.get_team("default")
        assert await gw.spend.get(team.id) == pytest.approx(before)


async def test_failed_requests_are_recorded_but_cost_nothing(gw_client):
    client, gw = gw_client
    gw.registry.get("flaky").set_fault(mode="error", status=500)
    await client.post("/v1/chat/completions", json=chat_body(model="solo"), headers=AUTH)
    report = (await client.get("/admin/usage", headers=ADMIN)).json()
    assert report["total_requests"] == 1 and report["total_cost_usd"] == 0


async def test_provider_status_and_fault_control(gw_client):
    client, _ = gw_client
    resp = await client.put("/admin/providers/flaky/fault", json={"mode": "error", "status": 503}, headers=ADMIN)
    assert resp.json()["fault"]["mode"] == "error"
    assert (await client.put("/admin/providers/mock/fault", json={"mode": "error"}, headers=ADMIN)).status_code == 404
    assert (await client.put("/admin/providers/flaky/fault", json={"mode": "bogus"}, headers=ADMIN)).status_code == 400
    for _ in range(3):
        await client.post("/v1/chat/completions", json=chat_body(model="ha"), headers=AUTH)
    providers = {p["name"]: p for p in (await client.get("/admin/providers", headers=ADMIN)).json()["data"]}
    assert providers["flaky"]["circuit"] == "open"
    await client.post("/admin/providers/flaky/breaker/reset", headers=ADMIN)
    providers = {p["name"]: p for p in (await client.get("/admin/providers", headers=ADMIN)).json()["data"]}
    assert providers["flaky"]["circuit"] == "closed"


async def test_admin_routes_show_failover_order(gw_client):
    client, _ = gw_client
    assert (await client.get("/admin/routes")).status_code == 401
    routes = {r["name"]: r for r in (await client.get("/admin/routes", headers=ADMIN)).json()["data"]}

    ha = routes["ha"]
    assert ha["kind"] == "chat" and ha["available"] is True
    assert [(t["provider"], t["model"]) for t in ha["targets"]] == [("flaky", "m1"), ("backup", "m1")]
    assert all(t["enabled"] and t["circuit"] == "closed" for t in ha["targets"])

    # "cheapest" lists targets in the order a request would actually try them.
    assert [t["provider"] for t in routes["cheap"]["targets"]] == ["mock", "backup", "flaky"]
    assert routes["cheap"]["targets"][0]["price_per_million"] == {"input": 1000.0, "output": 1000.0}
    assert routes["embed"]["kind"] == "embedding"
