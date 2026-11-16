"""Prometheus metrics. Scraped from GET /metrics.

Label hygiene: every label value comes from a bounded set (route names from
config, provider names, team names). Never label by request id, key or prompt -
unbounded label values ("high cardinality") blow up Prometheus memory.
"""
from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

_LATENCY_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120)

REQUESTS = Counter(
    "gateway_requests_total", "Chat/embedding requests by outcome",
    ["route", "status", "cache", "stream"],
)
REQUEST_DURATION = Histogram(
    "gateway_request_duration_seconds", "End-to-end request latency",
    ["route", "stream", "cache"], buckets=_LATENCY_BUCKETS,
)
TTFB = Histogram(
    "gateway_stream_ttfb_seconds", "Time to first streamed chunk",
    ["route"], buckets=_LATENCY_BUCKETS,
)
INFLIGHT = Gauge("gateway_inflight_requests", "HTTP requests currently being handled")

PROVIDER_REQUESTS = Counter(
    "gateway_provider_requests_total", "Upstream attempts by outcome",
    ["provider", "model", "outcome"],
)
PROVIDER_DURATION = Histogram(
    "gateway_provider_duration_seconds", "Upstream attempt latency (TTFB for streams)",
    ["provider"], buckets=_LATENCY_BUCKETS,
)
FAILOVERS = Counter(
    "gateway_failovers_total", "Requests served by a target other than the first choice", ["route"]
)
CIRCUIT_STATE = Gauge(
    "gateway_circuit_state", "Circuit breaker state (0=closed, 1=half_open, 2=open)", ["provider"]
)
CIRCUIT_TRANSITIONS = Counter(
    "gateway_circuit_transitions_total", "Circuit breaker state changes", ["provider", "to"]
)

RATE_LIMITED = Counter("gateway_rate_limited_total", "Requests rejected by rate limiting", ["team"])
BUDGET_REJECTED = Counter("gateway_budget_rejected_total", "Requests rejected by budget cutoff", ["team"])
LIMITER_ERRORS = Counter("gateway_limiter_errors_total", "Rate limiter backend errors (failed open)")

TOKENS = Counter("gateway_tokens_total", "Tokens processed", ["team", "provider", "model", "kind"])
COST = Counter("gateway_cost_usd_total", "Spend in USD", ["team", "provider", "model"])

CACHE_LOOKUPS = Counter("gateway_cache_lookups_total", "Cache lookups", ["layer", "result"])
SEMANTIC_REJECTIONS = Counter(
    "gateway_semantic_rejections_total",
    "Semantic candidates above the similarity threshold that verification refused to serve",
    ["stage"],
)
SEMANTIC_SIMILARITY = Histogram(
    "gateway_semantic_similarity", "Similarity of the best semantic candidate",
    buckets=(0.5, 0.6, 0.7, 0.75, 0.8, 0.85, 0.9, 0.925, 0.95, 0.975, 0.99, 1.0),
)
SEMANTIC_JUDGE_CALLS = Counter("gateway_semantic_judge_calls_total", "LLM judge calls", ["verdict"])
EMBEDDER_ERRORS = Counter("gateway_embedder_errors_total", "Embedding failures (cache skipped)")

USAGE_QUEUE_DEPTH = Gauge("gateway_usage_queue_depth", "Usage records waiting to be written")
USAGE_DROPPED = Counter("gateway_usage_dropped_total", "Usage records dropped because the queue was full")
