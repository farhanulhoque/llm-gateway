"""Routing: turn the client's `model` string into an ordered list of targets.

A *route* is a public model name (e.g. "fast") mapped to candidate
(provider, model) targets plus a strategy for ordering them. The failover
executor then walks the ordered list. Routing decides the order; failover
decides how far down the list a request has to go.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..config import GatewayConfig
from ..cost import Pricing
from ..errors import GatewayError
from ..providers.registry import ProviderRegistry


@dataclass(frozen=True)
class Target:
    provider: str
    model: str


@dataclass
class ResolvedRoute:
    name: str
    kind: str
    strategy: str
    targets: list[Target]


class LatencyTracker:
    """Exponentially weighted moving average of observed latency per target.

    EWMA = alpha * new + (1 - alpha) * old: recent samples count more, so the
    estimate follows a provider that is slowing down without storing history.
    """

    def __init__(self, alpha: float = 0.2) -> None:
        self.alpha = alpha
        self._ewma: dict[Target, float] = {}

    def observe(self, target: Target, seconds: float) -> None:
        previous = self._ewma.get(target)
        self._ewma[target] = seconds if previous is None else (
            self.alpha * seconds + (1 - self.alpha) * previous
        )

    def get(self, target: Target) -> float | None:
        return self._ewma.get(target)

    def snapshot(self) -> dict[str, float]:
        return {f"{t.provider}/{t.model}": round(v, 4) for t, v in self._ewma.items()}


class Router:
    def __init__(
        self,
        config: GatewayConfig,
        registry: ProviderRegistry,
        pricing: Pricing,
        latency: LatencyTracker,
    ) -> None:
        self.config = config
        self.registry = registry
        self.pricing = pricing
        self.latency = latency

    def available_routes(self, kind: str | None = None) -> list[str]:
        names = []
        for name, route in self.config.models.items():
            if kind and route.kind != kind:
                continue
            if any(self.registry.get(t.provider) for t in route.targets):
                names.append(name)
        return names

    def resolve(self, model: str, *, kind: str = "chat", needs_tools: bool = False) -> ResolvedRoute:
        route = self.config.models.get(model)
        if route is not None:
            if route.kind != kind:
                raise GatewayError(
                    400, f"Model '{model}' is a {route.kind} model and cannot serve {kind} requests.",
                    type="invalid_request_error", code="model_kind_mismatch", param="model",
                )
            targets = [Target(t.provider, t.model) for t in route.targets]
            strategy = route.strategy
        elif "/" in model:
            # Direct addressing: "provider/model" reaches any enabled provider
            # without needing a route entry (no failover: a single target).
            provider, _, upstream_model = model.partition("/")
            if provider not in self.config.providers or not upstream_model:
                raise self._not_found(model)
            targets = [Target(provider, upstream_model)]
            strategy = "priority"
        else:
            raise self._not_found(model)

        enabled = [t for t in targets if self.registry.get(t.provider) is not None]
        if not enabled:
            raise GatewayError(
                503, f"No enabled provider can serve model '{model}'.",
                type="gateway_error", code="no_provider_available",
            )
        if needs_tools:
            capable = [t for t in enabled if self.registry.get(t.provider).supports_tools]  # type: ignore[union-attr]
            if not capable:
                raise GatewayError(
                    400, f"No provider behind model '{model}' supports tool calls.",
                    type="invalid_request_error", code="tools_not_supported", param="tools",
                )
            enabled = capable

        return ResolvedRoute(name=model, kind=kind, strategy=strategy, targets=self._order(enabled, strategy))

    def _order(self, targets: list[Target], strategy: str) -> list[Target]:
        # sorted() is stable: ties keep the order written in the config file.
        if strategy == "cheapest":
            return sorted(targets, key=lambda t: self.pricing.blended(t.provider, t.model))
        if strategy == "fastest":
            # Targets never observed sort first so they get sampled at least once.
            return sorted(targets, key=lambda t: self.latency.get(t) or 0.0)
        return targets

    @staticmethod
    def _not_found(model: str) -> GatewayError:
        return GatewayError(
            404, f"The model '{model}' does not exist. See GET /v1/models.",
            type="invalid_request_error", code="model_not_found", param="model",
        )
