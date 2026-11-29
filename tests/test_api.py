"""The OpenAI-compatible surface: shapes, auth, validation."""
from tests.conftest import AUTH, chat_body


async def test_health_needs_no_auth(gw_client):
    client, _ = gw_client
    assert (await client.get("/health")).json() == {"status": "ok"}
    ready = await client.get("/ready")
    assert ready.status_code == 200 and ready.json()["status"] == "ready"


async def test_chat_completion_has_openai_shape(gw_client):
    client, _ = gw_client
    resp = await client.post("/v1/chat/completions", json=chat_body("hi there"), headers=AUTH)
    assert resp.status_code == 200
    data = resp.json()
    assert data["object"] == "chat.completion"
    assert data["id"].startswith("chatcmpl-")
    assert data["model"] == "mock"                      # the public name the client asked for
    choice = data["choices"][0]
    assert choice["message"]["role"] == "assistant"
    assert "hi there" in choice["message"]["content"]
    assert choice["finish_reason"] == "stop"
    usage = data["usage"]
    assert usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"] > 0
    assert resp.headers["x-gateway-provider"] == "mock"
    assert resp.headers["x-gateway-model"] == "m1"
    assert resp.headers["x-request-id"]


async def test_unknown_optional_params_are_accepted(gw_client):
    client, _ = gw_client
    body = chat_body(top_p=0.9, presence_penalty=0.1, seed=7, some_future_param={"a": 1})
    assert (await client.post("/v1/chat/completions", json=body, headers=AUTH)).status_code == 200


async def test_content_parts_are_supported(gw_client):
    client, _ = gw_client
    body = {"model": "mock", "messages": [{"role": "user", "content": [{"type": "text", "text": "parts!"}]}]}
    resp = await client.post("/v1/chat/completions", json=body, headers=AUTH)
    assert "parts!" in resp.json()["choices"][0]["message"]["content"]


async def test_missing_and_invalid_keys_are_rejected(gw_client):
    client, _ = gw_client
    missing = await client.post("/v1/chat/completions", json=chat_body())
    assert missing.status_code == 401 and missing.json()["error"]["code"] == "missing_api_key"
    wrong = await client.post("/v1/chat/completions", json=chat_body(), headers={"Authorization": "Bearer nope"})
    assert wrong.status_code == 401 and wrong.json()["error"]["code"] == "invalid_api_key"


async def test_validation_errors_use_openai_envelope(gw_client):
    client, _ = gw_client
    resp = await client.post("/v1/chat/completions", json={"model": "mock"}, headers=AUTH)
    assert resp.status_code == 400
    error = resp.json()["error"]
    assert error["type"] == "invalid_request_error" and error["param"] == "messages"


async def test_unknown_model_is_404(gw_client):
    client, _ = gw_client
    resp = await client.post("/v1/chat/completions", json=chat_body(model="nope"), headers=AUTH)
    assert resp.status_code == 404 and resp.json()["error"]["code"] == "model_not_found"


async def test_direct_provider_addressing(gw_client):
    client, _ = gw_client
    resp = await client.post("/v1/chat/completions", json=chat_body(model="backup/anything"), headers=AUTH)
    assert resp.status_code == 200
    assert resp.headers["x-gateway-provider"] == "backup"
    assert resp.headers["x-gateway-model"] == "anything"


async def test_n_greater_than_one_is_rejected(gw_client):
    client, _ = gw_client
    resp = await client.post("/v1/chat/completions", json=chat_body(n=2), headers=AUTH)
    assert resp.status_code == 400 and resp.json()["error"]["param"] == "n"


async def test_tools_require_a_capable_provider(gw_client):
    client, _ = gw_client
    body = chat_body(tools=[{"type": "function", "function": {"name": "f", "parameters": {}}}])
    resp = await client.post("/v1/chat/completions", json=body, headers=AUTH)
    assert resp.status_code == 400 and resp.json()["error"]["code"] == "tools_not_supported"


async def test_models_endpoint_lists_routes(gw_client):
    client, _ = gw_client
    ids = {m["id"] for m in (await client.get("/v1/models", headers=AUTH)).json()["data"]}
    assert {"mock", "ha", "embed"} <= ids


async def test_embeddings_endpoint(gw_client):
    client, _ = gw_client
    resp = await client.post("/v1/embeddings", json={"model": "embed", "input": ["a b c", "d e f"]}, headers=AUTH)
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["data"]) == 2 and len(data["data"][0]["embedding"]) == 512
    assert data["usage"]["prompt_tokens"] > 0
    wrong_kind = await client.post("/v1/embeddings", json={"model": "mock", "input": "x"}, headers=AUTH)
    assert wrong_kind.status_code == 400


async def test_metrics_endpoint_exposes_prometheus_text(gw_client):
    client, _ = gw_client
    await client.post("/v1/chat/completions", json=chat_body(), headers=AUTH)
    text = (await client.get("/metrics")).text
    assert "gateway_requests_total" in text and "gateway_provider_requests_total" in text


async def test_console_is_served_same_origin(gw_client):
    """The browser console is static and unauthenticated, like /docs."""
    client, _ = gw_client
    root = await client.get("/")
    assert root.status_code == 307 and root.headers["location"] == "/playground"

    page = await client.get("/playground")
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert page.headers["cache-control"] == "no-cache"
    assert "/static/app.js" in page.text and "/static/app.css" in page.text

    script = await client.get("/static/app.js")
    assert script.status_code == 200 and script.headers["cache-control"] == "no-cache"
    assert "/v1/chat/completions" in script.text and "/v1/models" in script.text
    # Relative URLs only: an absolute origin would break the page behind a proxy.
    assert "http://localhost" not in script.text and "http://127.0.0.1" not in script.text
    assert (await client.get("/static/app.css")).status_code == 200

    paths = (await client.get("/openapi.json")).json()["paths"]
    assert "/" not in paths and "/playground" not in paths


async def test_models_report_their_kind(gw_client):
    client, _ = gw_client
    data = (await client.get("/v1/models", headers=AUTH)).json()["data"]
    kinds = {m["id"]: m["kind"] for m in data}
    assert kinds["mock"] == "chat" and kinds["embed"] == "embedding"

