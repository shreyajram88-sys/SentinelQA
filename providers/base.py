"""Provider protocol for hosted or local model adapters."""

from typing import Protocol


class LLMProvider(Protocol):
    """Minimal provider contract; evaluation orchestration is pending."""

    def generate(self, prompt: str) -> str:
        """Generate a response for one prompt."""
