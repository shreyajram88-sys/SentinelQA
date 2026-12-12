"""Provider contract shared by all adapters."""

from typing import Protocol

from sentinelqa.domain.generation import GenerationRequest, GenerationResult, ProviderErrorInfo


class ProviderError(Exception):
    """Raised by adapters for a failed call; carries only sanitized information."""

    def __init__(self, info: ProviderErrorInfo) -> None:
        super().__init__(info.message)
        self.info = info


class LLMProvider(Protocol):
    name: str

    def resolve_model(self, request: GenerationRequest) -> str:
        """Return the model that would serve this request."""
        ...

    def generate(self, request: GenerationRequest) -> GenerationResult:
        """Make exactly one call. Raise ProviderError on failure; never retry."""
        ...
