"""OpenTelemetry tracing.

Spans are created through the OTel *API* everywhere. With no SDK configured the
API is a no-op, so tracing costs nothing unless GATEWAY_OTEL_ENABLED=true, in
which case spans are exported over OTLP/HTTP (endpoint taken from the standard
OTEL_EXPORTER_OTLP_ENDPOINT variable, e.g. http://localhost:4318).
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Any, Iterator

from opentelemetry import trace
from opentelemetry.propagate import extract

from ..settings import Settings

logger = logging.getLogger("gateway.tracing")
tracer = trace.get_tracer("llm-gateway")
_configured = False


def setup_tracing(settings: Settings) -> None:
    global _configured
    if not settings.otel_enabled or _configured:
        return
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": settings.otel_service_name}))
    # BatchSpanProcessor exports on a background thread: never on the request path.
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    _configured = True
    logger.info("OpenTelemetry tracing enabled")


@contextmanager
def span(name: str, *, parent: Any = None, **attributes: Any) -> Iterator[trace.Span]:
    with tracer.start_as_current_span(name, context=parent) as current:
        for key, value in attributes.items():
            if value is not None:
                current.set_attribute(key, value)
        yield current


def context_from_headers(headers: dict[str, str]) -> Any:
    """Continue a trace started by the caller (W3C traceparent header)."""
    return extract(headers)
