"""Gemini prices, for the cost estimate on the admin overview.

Standard paid tier, USD per 1 million tokens. Thinking tokens are billed at
the output rate. Images are billed as input tokens, already counted by the
API in prompt_token_count.

When Google changes a price, or production switches to a model not listed
here: update the table and PRICES_AS_OF. Each request's cost is saved when
the request is made, so a change applies to new requests only and past
months keep the price they were billed at. A model with no price here is
counted as an unpriced request (shown on the card) and costs nothing in the
estimate.
"""
from dataclasses import dataclass

PRICES_AS_OF = "2026-12-04"
PRICES_SOURCE = "https://ai.google.dev/gemini-api/docs/pricing"


@dataclass(frozen=True)
class Price:
    input_per_m: float
    output_per_m: float  # output and thinking


PRICES: dict[str, Price] = {
    "gemini-3.5-flash-lite": Price(input_per_m=0.30, output_per_m=2.50),
}


def cost_usd(model: str, input_tokens: int, output_tokens: int, thinking_tokens: int) -> float | None:
    """Estimated cost of one request, or None when the model has no price."""
    price = PRICES.get(model)
    if price is None:
        return None
    return (input_tokens * price.input_per_m
            + (output_tokens + thinking_tokens) * price.output_per_m) / 1_000_000
