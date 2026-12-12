"""Deterministic development provider requiring no credentials or network."""


class MockProvider:
    """Simple predictable provider useful for tests and local wiring."""

    def __init__(self, response: str = "mock response") -> None:
        self.response = response

    def generate(self, prompt: str) -> str:
        """Return the configured response without transmitting the prompt."""
        del prompt
        return self.response
