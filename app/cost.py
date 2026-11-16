"""Pricing and token estimation."""
from __future__ import annotations

import math

from .config import GatewayConfig, Price
from .schemas import ChatCompletionRequest, content_text


def estimate_tokens(text: str) -> int:
    """Rough token estimate (~4 characters per token for English).

    Only used as a fallback when a provider does not report usage; real counts
    from the provider are always preferred. Records built from this estimate are
    flagged `usage_estimated` so they can be told apart.
    """
    return max(1, math.ceil(len(text) / 4)) if text else 0


def estimate_prompt_tokens(req: ChatCompletionRequest) -> int:
    # +4 per message approximates the role/formatting overhead of chat templates.
    return sum(estimate_tokens(content_text(m.content)) + 4 for m in req.messages)


class Pricing:
    def __init__(self, config: GatewayConfig) -> None:
        self._prices = config.pricing

    def price(self, provider: str, model: str) -> Price:
        return self._prices.get(provider, {}).get(model) or Price()

    def cost(self, provider: str, model: str, prompt_tokens: int, completion_tokens: int) -> float:
        price = self.price(provider, model)
        return (prompt_tokens * price.input + completion_tokens * price.output) / 1_000_000

    def blended(self, provider: str, model: str) -> float:
        """Single number used to rank targets for the 'cheapest' strategy."""
        price = self.price(provider, model)
        return price.input + price.output
