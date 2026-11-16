"""Generates dashboards/gateway.json. Edit the panel list below, then run:

    python observability/grafana/build_dashboard.py
"""
from __future__ import annotations

import json
from pathlib import Path

DS = {"type": "prometheus", "uid": "prometheus"}
W = "$__rate_interval"
panels: list[dict] = []
_next_id = 1


def _panel(kind: str, title: str, targets: list[tuple[str, str]], grid: tuple[int, int, int, int], unit: str = "short", **extra) -> None:
    global _next_id
    x, y, w, h = grid
    defaults: dict = {"unit": unit}
    if kind == "stat":
        defaults["color"] = {"mode": "thresholds"}
        defaults["thresholds"] = {"mode": "absolute", "steps": extra.pop("steps", [{"color": "green", "value": None}])}
    else:
        defaults["custom"] = {"lineWidth": 2, "fillOpacity": 10, "showPoints": "never", "spanNulls": True}
        if extra.pop("stack", False):
            defaults["custom"]["stacking"] = {"mode": "normal"}
    if "max" in extra:
        defaults["max"] = extra.pop("max")
    if "min" in extra:
        defaults["min"] = extra.pop("min")
    panel = {
        "id": _next_id, "type": kind, "title": title, "datasource": DS,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "fieldConfig": {"defaults": defaults, "overrides": []},
        "targets": [
            {"refId": chr(65 + i), "datasource": DS, "expr": expr, "legendFormat": legend, **({"instant": False})}
            for i, (expr, legend) in enumerate(targets)
        ],
        "options": (
            {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}, "colorMode": "value", "graphMode": "area"}
            if kind == "stat"
            else {"legend": {"displayMode": "table", "placement": "bottom", "calcs": ["lastNotNull", "max"]}, "tooltip": {"mode": "multi"}}
        ),
    }
    if "description" in extra:
        panel["description"] = extra.pop("description")
    panels.append(panel)
    _next_id += 1


def stat(*a, **k): _panel("stat", *a, **k)          # noqa: E704
def graph(*a, **k): _panel("timeseries", *a, **k)   # noqa: E704


def quantile(q: float, metric: str, by: str = "") -> str:
    group = f"le, {by}" if by else "le"
    return f"histogram_quantile({q}, sum by ({group}) (rate({metric}_bucket[{W}])))"


UPSTREAM_FAIL = 'status=~"upstream_error|upstream_timeout|all_providers_unavailable|stream_interrupted"'

# ---- row 1: headline numbers
stat("Requests / sec", [(f"sum(rate(gateway_requests_total[{W}]))", "req/s")], (0, 0, 4, 4), "reqps")
stat("Upstream failure rate",
     [(f"sum(rate(gateway_requests_total{{{UPSTREAM_FAIL}}}[{W}])) / clamp_min(sum(rate(gateway_requests_total[{W}])), 1e-9)", "failed")],
     (4, 0, 4, 4), "percentunit",
     steps=[{"color": "green", "value": None}, {"color": "orange", "value": 0.01}, {"color": "red", "value": 0.05}],
     description="Requests the gateway could not serve from any provider. Client errors (401/404/429/402) are not failures.")
stat("p95 latency", [(quantile(0.95, "gateway_request_duration_seconds"), "p95")], (8, 0, 4, 4), "s")
stat("Cache hit rate",
     [(f'sum(rate(gateway_requests_total{{cache=~"exact|semantic"}}[{W}])) / clamp_min(sum(rate(gateway_requests_total{{cache=~"exact|semantic|miss"}}[{W}])), 1e-9)', "hits")],
     (12, 0, 4, 4), "percentunit", description="Share of cacheable requests answered from cache.")
stat("Total spend", [("sum(gateway_cost_usd_total)", "USD")], (16, 0, 4, 4), "currencyUSD",
     description="Since this gateway process started. The usage table (GET /admin/usage) is the durable record.")
stat("In-flight requests", [("gateway_inflight_requests", "in flight")], (20, 0, 4, 4))

# ---- row 2: latency and traffic
graph("Request latency percentiles",
      [(quantile(q, "gateway_request_duration_seconds"), f"p{int(q * 100)}") for q in (0.5, 0.95, 0.99)], (0, 4, 12, 8), "s")
graph("Requests by outcome", [(f"sum by (status) (rate(gateway_requests_total[{W}]))", "{{status}}")], (12, 4, 12, 8), "reqps", stack=True)

# ---- row 3: providers, failover, breaker
graph("Upstream attempts by provider and outcome",
      [(f"sum by (provider, outcome) (rate(gateway_provider_requests_total[{W}]))", "{{provider}} / {{outcome}}")], (0, 12, 8, 8), "reqps")
graph("Circuit breaker state", [("gateway_circuit_state", "{{provider}}")], (8, 12, 8, 8), min=0, max=2,
      description="0 = closed (healthy), 1 = half-open (probing), 2 = open (provider skipped).")
graph("Failovers / sec", [(f"sum by (route) (rate(gateway_failovers_total[{W}]))", "{{route}}")], (16, 12, 8, 8), "reqps",
      description="Requests served by a target other than the route's first choice.")

# ---- row 4: provider latency, streaming
graph("Upstream latency p95 by provider", [(quantile(0.95, "gateway_provider_duration_seconds", "provider"), "{{provider}}")], (0, 20, 12, 8), "s")
graph("Streaming time-to-first-chunk",
      [(quantile(q, "gateway_stream_ttfb_seconds"), f"p{int(q * 100)}") for q in (0.5, 0.95)], (12, 20, 12, 8), "s")

# ---- row 5: money
graph("Spend by team (cumulative USD)", [("sum by (team) (gateway_cost_usd_total)", "{{team}}")], (0, 28, 8, 8), "currencyUSD")
graph("Tokens / sec by provider", [(f"sum by (provider, kind) (rate(gateway_tokens_total[{W}]))", "{{provider}} {{kind}}")], (8, 28, 8, 8))
graph("Rejected by limits",
      [(f"sum by (team) (rate(gateway_rate_limited_total[{W}]))", "rate limited: {{team}}"),
       (f"sum by (team) (rate(gateway_budget_rejected_total[{W}]))", "over budget: {{team}}")], (16, 28, 8, 8), "reqps")

# ---- row 6: cache
graph("Cache lookups", [(f"sum by (layer, result) (rate(gateway_cache_lookups_total[{W}]))", "{{layer}} {{result}}")], (0, 36, 8, 8), "reqps")
graph("Semantic candidates refused by verification",
      [(f"sum by (stage) (rate(gateway_semantic_rejections_total[{W}]))", "{{stage}}")], (8, 36, 8, 8), "reqps",
      description="Each of these was similar enough to be served by a threshold-only semantic cache, and would have been a wrong answer or an unverifiable one.")
graph("Semantic judge calls", [(f"sum by (verdict) (rate(gateway_semantic_judge_calls_total[{W}]))", "{{verdict}}")], (16, 36, 8, 8), "reqps")

dashboard = {
    "uid": "llm-gateway", "title": "LLM Gateway", "tags": ["llm-gateway"], "timezone": "browser",
    "schemaVersion": 39, "version": 1, "refresh": "5s", "time": {"from": "now-15m", "to": "now"},
    "editable": True, "graphTooltip": 1, "panels": panels, "templating": {"list": []}, "annotations": {"list": []},
}
out = Path(__file__).parent / "dashboards" / "gateway.json"
out.write_text(json.dumps(dashboard, indent=2) + "\n", encoding="utf-8")
print(f"wrote {out} ({len(panels)} panels)")
