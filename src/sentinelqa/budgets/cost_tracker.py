"""Cost estimation from user-configured prices. Unknown prices stay unknown."""

from dataclasses import dataclass

from sentinelqa.core.config import Settings
from sentinelqa.domain.generation import TokenUsage


@dataclass(frozen=True)
class PriceTable:
    input_per_million: float
    output_per_million: float

    @classmethod
    def from_settings(cls, settings: Settings) -> "PriceTable | None":
        inp = settings.groq_input_cost_per_million
        out = settings.groq_output_cost_per_million
        return cls(inp, out) if inp is not None and out is not None else None

    def estimate(self, usage: TokenUsage | None) -> float | None:
        if usage is None:
            return None
        return (
            usage.prompt_tokens * self.input_per_million
            + usage.completion_tokens * self.output_per_million
        ) / 1_000_000
