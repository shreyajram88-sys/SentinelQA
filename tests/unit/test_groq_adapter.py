"""The Groq adapter is tested against a fake client. No request leaves the machine."""

from types import SimpleNamespace
from typing import Any

import groq
import httpx
import pytest

from sentinelqa.core.config import Settings
from sentinelqa.core.exceptions import ProviderConfigurationError
from sentinelqa.domain.generation import GenerationRequest, ProviderErrorKind
from sentinelqa.providers.base import ProviderError
from sentinelqa.providers.factory import build_provider
from sentinelqa.providers.groq_provider import GroqProvider


def configured(**overrides: Any) -> Settings:
    return Settings(_env_file=None, groq_api_key="test-key", groq_model="test-model", **overrides)


class FakeClient:
    def __init__(self, outcome: Any) -> None:
        self.outcome = outcome
        self.arguments: dict[str, Any] = {}
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **arguments: Any) -> Any:
        self.arguments = arguments
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def completion(usage: Any) -> Any:
    choice = SimpleNamespace(message=SimpleNamespace(content="answer"), finish_reason="stop")
    return SimpleNamespace(choices=[choice], usage=usage, model="served-model")


def status_error(
    cls: type[groq.APIStatusError], status: int, headers: dict[str, str] | None = None
) -> Exception:
    request = httpx.Request("POST", "https://example.invalid")
    response = httpx.Response(status, request=request, headers=headers)
    return cls("SECRET PROMPT TEXT", response=response, body=None)


def test_maps_request_and_response() -> None:
    client = FakeClient(completion(SimpleNamespace(prompt_tokens=4, completion_tokens=2)))
    request = GenerationRequest.from_text("hi", system="be brief").model_copy(update={"seed": 1})
    result = GroqProvider(configured(), client=client).generate(request)
    assert client.arguments["model"] == "test-model"
    assert client.arguments["seed"] == 1
    assert client.arguments["messages"][0] == {"role": "system", "content": "be brief"}
    assert result.text == "answer" and result.model == "served-model"
    assert result.usage and result.usage.total_tokens == 6


def test_missing_usage_stays_unknown() -> None:
    provider = GroqProvider(configured(), client=FakeClient(completion(None)))
    assert provider.generate(GenerationRequest.from_text("hi")).usage is None


@pytest.mark.parametrize(
    ("failure", "kind", "retryable"),
    [
        (status_error(groq.RateLimitError, 429), ProviderErrorKind.RATE_LIMIT, True),
        (status_error(groq.AuthenticationError, 401), ProviderErrorKind.AUTHENTICATION, False),
        (status_error(groq.NotFoundError, 404), ProviderErrorKind.MODEL_UNAVAILABLE, False),
        (status_error(groq.BadRequestError, 400), ProviderErrorKind.INVALID_REQUEST, False),
        (status_error(groq.InternalServerError, 500), ProviderErrorKind.SERVER, True),
        (
            groq.APITimeoutError(request=httpx.Request("POST", "https://example.invalid")),
            ProviderErrorKind.TIMEOUT,
            True,
        ),
        (
            groq.APIConnectionError(request=httpx.Request("POST", "https://example.invalid")),
            ProviderErrorKind.CONNECTION,
            True,
        ),
        (RuntimeError("SECRET PROMPT TEXT"), ProviderErrorKind.UNKNOWN, False),
    ],
)
def test_errors_are_classified_and_sanitized(
    failure: Exception, kind: ProviderErrorKind, retryable: bool
) -> None:
    provider = GroqProvider(configured(), client=FakeClient(failure))
    with pytest.raises(ProviderError) as caught:
        provider.generate(GenerationRequest.from_text("hi"))
    assert caught.value.info.kind is kind
    assert caught.value.info.retryable is retryable
    assert "SECRET" not in caught.value.info.message
    assert caught.value.__suppress_context__


def test_malformed_response_is_a_provider_error() -> None:
    empty = SimpleNamespace(choices=[], usage=None, model="m")
    provider = GroqProvider(configured(), client=FakeClient(empty))
    with pytest.raises(ProviderError, match="malformed"):
        provider.generate(GenerationRequest.from_text("hi"))


@pytest.mark.parametrize(("header", "expected"), [("12", 12.0), ("soon", None)])
def test_reads_retry_after(header: str, expected: float | None) -> None:
    failure = status_error(groq.RateLimitError, 429, {"retry-after": header})
    provider = GroqProvider(configured(), client=FakeClient(failure))
    with pytest.raises(ProviderError) as caught:
        provider.generate(GenerationRequest.from_text("hi"))
    assert caught.value.info.retry_after_seconds == expected


def test_factory_defaults_to_mock_and_never_falls_back() -> None:
    assert build_provider(Settings(_env_file=None)).name == "mock"
    with pytest.raises(ProviderConfigurationError):
        build_provider(Settings(_env_file=None), "groq")
    with pytest.raises(ProviderConfigurationError, match="unknown"):
        build_provider(Settings(_env_file=None), "openai")


def test_factory_builds_groq_without_making_a_request() -> None:
    settings = configured(
        provider="groq",
        requests_per_minute=10,
        groq_input_cost_per_million=1.0,
        groq_output_cost_per_million=1.0,
        cost_protection_enabled=False,
    )
    assert build_provider(settings).name == "groq"


def test_blank_environment_values_mean_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REQUESTS_PER_MINUTE", "")
    monkeypatch.setenv("MAX_COST_USD", "")
    settings = Settings(_env_file=None)
    assert settings.requests_per_minute is None and settings.max_cost_usd is None
