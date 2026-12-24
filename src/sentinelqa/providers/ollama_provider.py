"""Ollama adapter for models running on this computer. Nothing is sent during construction."""

import time
from typing import Any

import httpx

from sentinelqa.core.config import Settings
from sentinelqa.core.exceptions import ProviderConfigurationError
from sentinelqa.domain.generation import (
    GenerationRequest,
    GenerationResult,
    ProviderErrorInfo,
    ProviderErrorKind,
    TokenUsage,
)
from sentinelqa.providers.base import ProviderError

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class OllamaProvider:
    """One local chat completion per `generate` call.

    Ollama can also forward a model to its hosted service. Those models are refused, so an
    evaluation stays free and its prompts stay on this computer.
    """

    name = "ollama"

    def __init__(self, settings: Settings, *, transport: httpx.BaseTransport | None = None) -> None:
        if not settings.ollama_model:
            raise ProviderConfigurationError("OLLAMA_MODEL must be configured to use Ollama")
        _refuse_cloud_name(settings.ollama_model)
        try:
            url = httpx.URL(settings.ollama_base_url)
        except httpx.InvalidURL:
            url = httpx.URL("")
        if url.scheme != "http" or url.host not in _LOCAL_HOSTS:
            raise ProviderConfigurationError(
                "OLLAMA_BASE_URL must be an http address on this computer, "
                "such as http://127.0.0.1:11434"
            )
        self._model = settings.ollama_model
        # trust_env=False: a proxy from the environment must not see local prompts.
        self._client = httpx.Client(
            base_url=url,
            timeout=settings.ollama_timeout_seconds,
            transport=transport,
            trust_env=False,
        )
        self._confirmed_local: set[str] = set()

    def resolve_model(self, request: GenerationRequest) -> str:
        return request.model or self._model

    def generate(self, request: GenerationRequest) -> GenerationResult:
        model = self.resolve_model(request)
        self._require_local(model)
        options: dict[str, Any] = {
            "temperature": request.temperature,
            "num_predict": request.max_tokens,
        }
        if request.seed is not None:
            options["seed"] = request.seed
        started = time.perf_counter()
        body = self._post(
            "/api/chat",
            {
                "model": model,
                "messages": [message.model_dump() for message in request.messages],
                "stream": False,
                # On by default for models that can think; it would use up `num_predict`.
                "think": False,
                "options": options,
            },
        )
        latency_ms = (time.perf_counter() - started) * 1000
        try:
            return self._parse(body, model, latency_ms)
        except Exception:
            raise _malformed() from None

    def _require_local(self, model: str) -> None:
        """Ask Ollama, before sending any prompt, whether it would forward this model."""
        if model in self._confirmed_local:
            return
        _refuse_cloud_name(model)
        if self._post("/api/show", {"model": model}).get("remote_host"):
            raise ProviderError(
                ProviderErrorInfo(
                    kind=ProviderErrorKind.INVALID_REQUEST,
                    message="Ollama would forward this model to a remote host; use a local model",
                )
            )
        self._confirmed_local.add(model)

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._client.post(path, json=payload)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            # `from None`: error bodies can echo request content into tracebacks.
            raise ProviderError(_classify(exc)) from None
        try:
            body = response.json()
        except ValueError:
            raise _malformed() from None
        if not isinstance(body, dict):
            raise _malformed()
        return body

    def _parse(self, body: dict[str, Any], model: str, latency_ms: float) -> GenerationResult:
        prompt_tokens, completion_tokens = body.get("prompt_eval_count"), body.get("eval_count")
        usage = None
        if prompt_tokens is not None and completion_tokens is not None:
            usage = TokenUsage(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens)
        return GenerationResult(
            provider=self.name,
            requested_model=model,
            model=body.get("model"),
            text=body["message"]["content"],
            finish_reason=body.get("done_reason"),
            usage=usage,
            latency_ms=latency_ms,
            estimated_cost_usd=0.0,
        )


def _refuse_cloud_name(model: str) -> None:
    if model.lower().endswith((":cloud", "-cloud")):
        raise ProviderConfigurationError(
            "Ollama cloud models are not supported; choose a model that runs on this computer"
        )


def _malformed() -> ProviderError:
    return ProviderError(
        ProviderErrorInfo(
            kind=ProviderErrorKind.UNKNOWN, message="Ollama returned a malformed response"
        )
    )


def _classify(exc: httpx.HTTPError) -> ProviderErrorInfo:
    kind, retryable, suffix = ProviderErrorKind.UNKNOWN, False, ""
    if isinstance(exc, httpx.TimeoutException):
        kind, retryable = ProviderErrorKind.TIMEOUT, True
    elif isinstance(exc, httpx.TransportError):
        kind, retryable = ProviderErrorKind.CONNECTION, True
        suffix = " (is Ollama running?)"
    elif isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        suffix = f" (HTTP {status})"
        if status == 400:
            kind = ProviderErrorKind.INVALID_REQUEST
        elif status == 404:
            kind = ProviderErrorKind.MODEL_UNAVAILABLE
        elif status >= 500:
            kind, retryable = ProviderErrorKind.SERVER, True
    return ProviderErrorInfo(
        kind=kind, message=f"Ollama request failed: {kind.value}{suffix}", retryable=retryable
    )
