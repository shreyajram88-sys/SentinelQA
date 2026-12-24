"""The Ollama adapter is tested against an in-memory transport. No request leaves the process."""

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from sentinelqa.core.config import Settings
from sentinelqa.core.exceptions import ProviderConfigurationError
from sentinelqa.domain.generation import GenerationRequest, ProviderErrorKind
from sentinelqa.providers.base import ProviderError
from sentinelqa.providers.factory import build_provider
from sentinelqa.providers.ollama_provider import OllamaProvider

REPLY: dict[str, Any] = {
    "model": "llama3.2",
    "message": {"role": "assistant", "content": "answer"},
    "done": True,
    "done_reason": "stop",
    "prompt_eval_count": 4,
    "eval_count": 2,
}


def configured(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **{"ollama_model": "llama3.2", **overrides})


class Server:
    """Answers /api/show with `show` and /api/chat with `chat`, recording every request."""

    def __init__(
        self,
        chat: Callable[[httpx.Request], httpx.Response] | None = None,
        show: dict[str, Any] | None = None,
    ) -> None:
        self._chat = chat or (lambda _: httpx.Response(200, json=REPLY))
        self._show = show or {}
        self.requests: list[tuple[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.url.path, json.loads(request.content)))
        if request.url.path == "/api/show":
            return httpx.Response(200, json=self._show)
        return self._chat(request)

    def provider(self, **overrides: Any) -> OllamaProvider:
        return OllamaProvider(configured(**overrides), transport=httpx.MockTransport(self))


def test_maps_request_and_response() -> None:
    server = Server()
    request = GenerationRequest.from_text("hi", system="be brief").model_copy(update={"seed": 1})
    result = server.provider().generate(request)
    path, body = server.requests[-1]
    assert path == "/api/chat"
    assert body["model"] == "llama3.2" and body["stream"] is False
    assert body["think"] is False  # thinking would use up a short answer limit
    assert body["options"] == {"temperature": 0.0, "num_predict": 1024, "seed": 1}
    assert body["messages"][0] == {"role": "system", "content": "be brief"}
    assert (result.provider, result.text, result.finish_reason) == ("ollama", "answer", "stop")
    assert result.usage and result.usage.total_tokens == 6
    assert result.estimated_cost_usd == 0.0


def test_missing_usage_stays_unknown() -> None:
    reply = {k: v for k, v in REPLY.items() if not k.endswith("_count")}
    server = Server(lambda _: httpx.Response(200, json=reply))
    assert server.provider().generate(GenerationRequest.from_text("hi")).usage is None


@pytest.mark.parametrize("model", ["gemma4:cloud", "gpt-oss:120b-cloud"])
def test_a_cloud_model_name_is_refused(model: str) -> None:
    with pytest.raises(ProviderConfigurationError, match="cloud"):
        OllamaProvider(configured(ollama_model=model))


def test_a_remote_model_never_receives_the_prompt() -> None:
    server = Server(show={"remote_host": "https://ollama.com"})
    with pytest.raises(ProviderError) as caught:
        server.provider().generate(GenerationRequest.from_text("private"))
    assert caught.value.info.kind is ProviderErrorKind.INVALID_REQUEST
    assert [path for path, _ in server.requests] == ["/api/show"]


@pytest.mark.parametrize("url", ["https://ollama.com", "http://192.168.1.5:11434", "nonsense"])
def test_only_this_computer_may_be_the_server(url: str) -> None:
    with pytest.raises(ProviderConfigurationError, match="this computer"):
        OllamaProvider(configured(ollama_base_url=url))


def test_a_model_must_be_configured() -> None:
    with pytest.raises(ProviderConfigurationError, match="OLLAMA_MODEL"):
        OllamaProvider(configured(ollama_model=None))


@pytest.mark.parametrize(
    ("status", "kind", "retryable"),
    [
        (400, ProviderErrorKind.INVALID_REQUEST, False),
        (404, ProviderErrorKind.MODEL_UNAVAILABLE, False),
        (500, ProviderErrorKind.SERVER, True),
        (418, ProviderErrorKind.UNKNOWN, False),
    ],
)
def test_status_errors_are_classified_and_sanitized(
    status: int, kind: ProviderErrorKind, retryable: bool
) -> None:
    server = Server(lambda _: httpx.Response(status, json={"error": "SECRET PROMPT TEXT"}))
    with pytest.raises(ProviderError) as caught:
        server.provider().generate(GenerationRequest.from_text("hi"))
    assert (caught.value.info.kind, caught.value.info.retryable) == (kind, retryable)
    assert "SECRET" not in caught.value.info.message


@pytest.mark.parametrize(
    ("failure", "kind"),
    [
        (httpx.ReadTimeout("SECRET"), ProviderErrorKind.TIMEOUT),
        (httpx.ConnectError("SECRET"), ProviderErrorKind.CONNECTION),
    ],
)
def test_transport_errors_are_retryable(failure: Exception, kind: ProviderErrorKind) -> None:
    def fail(_: httpx.Request) -> httpx.Response:
        raise failure

    with pytest.raises(ProviderError) as caught:
        Server(fail).provider().generate(GenerationRequest.from_text("hi"))
    assert caught.value.info.kind is kind and caught.value.info.retryable
    assert "SECRET" not in caught.value.info.message


@pytest.mark.parametrize("body", [b"not json", b"[]", b'{"done": true}'])
def test_malformed_response_is_a_provider_error(body: bytes) -> None:
    server = Server(lambda _: httpx.Response(200, content=body))
    with pytest.raises(ProviderError, match="malformed"):
        server.provider().generate(GenerationRequest.from_text("hi"))


def test_factory_builds_ollama_without_making_a_request() -> None:
    assert build_provider(configured(provider="ollama")).name == "ollama"
