"""Deterministic development provider requiring no credentials or network."""

from collections.abc import Callable

from sentinelqa.domain.generation import GenerationRequest, GenerationResult, TokenUsage

MOCK_MODEL = "mock-1"


class MockProvider:
    """Return a fixed response, or one computed by `responder`.

    Token counts are whitespace word counts, not real tokenizer output.
    """

    name = "mock"

    def __init__(
        self,
        response: str = "mock response",
        responder: Callable[[GenerationRequest], str] | None = None,
    ) -> None:
        self.response = response
        self._responder = responder

    def resolve_model(self, request: GenerationRequest) -> str:
        return request.model or MOCK_MODEL

    def generate(self, request: GenerationRequest) -> GenerationResult:
        text = self._responder(request) if self._responder else self.response
        model = self.resolve_model(request)
        return GenerationResult(
            provider=self.name,
            requested_model=model,
            model=model,
            text=text,
            finish_reason="stop",
            usage=TokenUsage(
                prompt_tokens=sum(len(m.content.split()) for m in request.messages),
                completion_tokens=len(text.split()),
            ),
            estimated_cost_usd=0.0,
        )
