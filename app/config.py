"""Gateway topology loaded from YAML: providers, routes ("models") and pricing."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def _interpolate_env(text: str) -> str:
    """Replace ${VAR} / ${VAR:-default} with environment values."""
    return _ENV_PATTERN.sub(lambda m: os.environ.get(m.group(1), m.group(2) or ""), text)


class ProviderConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["openai", "anthropic", "ollama", "mock", "fault"]
    base_url: str | None = None
    api_key_env: str | None = None          # name of the env var holding the key
    timeout_seconds: float | None = None    # per-attempt override
    enabled: bool = True
    supports_tools: bool | None = None
    # openai-compatible: ask upstream to report token usage on streams
    stream_usage: bool = True
    # anthropic: max_tokens is mandatory there
    default_max_tokens: int = 1024
    # mock / fault: simulated behaviour
    latency_ms: float = 0.0
    jitter_ms: float = 0.0
    chunk_delay_ms: float = 0.0


class TargetConfig(BaseModel):
    provider: str
    model: str


class RouteConfig(BaseModel):
    strategy: Literal["priority", "cheapest", "fastest"] = "priority"
    kind: Literal["chat", "embedding"] = "chat"
    targets: list[TargetConfig] = Field(min_length=1)

    @field_validator("targets", mode="before")
    @classmethod
    def _expand_shorthand(cls, value: Any) -> Any:
        # Allow "provider/model" strings as shorthand for {provider, model}.
        out = []
        for item in value or []:
            if isinstance(item, str):
                provider, _, model = item.partition("/")
                out.append({"provider": provider, "model": model})
            else:
                out.append(item)
        return out


class Price(BaseModel):
    """USD per 1,000,000 tokens."""
    input: float = 0.0
    output: float = 0.0


class GatewayConfig(BaseModel):
    providers: dict[str, ProviderConfig]
    models: dict[str, RouteConfig] = Field(default_factory=dict)
    pricing: dict[str, dict[str, Price]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_references(self) -> "GatewayConfig":
        for route_name, route in self.models.items():
            if "/" in route_name:
                raise ValueError(f"route name '{route_name}' must not contain '/'")
            for target in route.targets:
                if target.provider not in self.providers:
                    raise ValueError(
                        f"route '{route_name}' references unknown provider '{target.provider}'"
                    )
        return self


def load_config(path: str | Path) -> GatewayConfig:
    raw = Path(path).read_text(encoding="utf-8")
    data = yaml.safe_load(_interpolate_env(raw)) or {}
    return GatewayConfig.model_validate(data)
