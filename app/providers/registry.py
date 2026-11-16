"""Builds provider instances from config and tracks which ones are usable."""
from __future__ import annotations

import logging
import os

from ..config import GatewayConfig, ProviderConfig
from ..settings import Settings
from .anthropic import AnthropicProvider
from .base import Provider
from .mock import FaultProvider, MockProvider
from .ollama import OllamaProvider
from .openai_compat import OpenAICompatProvider

logger = logging.getLogger("gateway.providers")


def build_provider(name: str, cfg: ProviderConfig, settings: Settings) -> Provider:
    if cfg.type == "openai":
        return OpenAICompatProvider(name, cfg, settings)
    if cfg.type == "anthropic":
        return AnthropicProvider(name, cfg, settings)
    if cfg.type == "ollama":
        return OllamaProvider(name, cfg, settings)
    if cfg.type == "mock":
        return MockProvider(name, cfg)
    if cfg.type == "fault":
        return FaultProvider(name, cfg)
    raise ValueError(f"unknown provider type: {cfg.type}")


class ProviderRegistry:
    def __init__(self, config: GatewayConfig, settings: Settings) -> None:
        self._providers: dict[str, Provider] = {}
        self.disabled: dict[str, str] = {}  # name -> reason
        for name, cfg in config.providers.items():
            if not cfg.enabled:
                self.disabled[name] = "disabled in config"
                continue
            if cfg.api_key_env and not os.environ.get(cfg.api_key_env):
                # Missing credentials are a normal state (e.g. no paid keys yet),
                # not an error: routes simply skip this provider.
                self.disabled[name] = f"env var {cfg.api_key_env} is not set"
                continue
            self._providers[name] = build_provider(name, cfg, settings)
        for name, reason in self.disabled.items():
            logger.info("provider %s disabled: %s", name, reason)
        logger.info("providers enabled: %s", ", ".join(self._providers) or "(none)")

    def get(self, name: str) -> Provider | None:
        return self._providers.get(name)

    def names(self) -> list[str]:
        return list(self._providers)

    def add(self, provider: Provider) -> None:
        """Register a pre-built provider (used by tests)."""
        self._providers[provider.name] = provider
        self.disabled.pop(provider.name, None)

    async def aclose(self) -> None:
        for provider in self._providers.values():
            await provider.aclose()
