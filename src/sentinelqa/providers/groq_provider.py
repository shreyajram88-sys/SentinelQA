"""Groq adapter. No request is made during import or construction."""

import time
from typing import Any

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


class GroqProvider:
    """One chat completion per `generate` call.

    SDK retries are disabled: ResilientProvider owns retrying, so attempts are counted
    against budgets exactly once.
    """

    name = "groq"

    def __init__(self, settings: Settings, client: Any | None = None) -> None:
        try:
            api_key, model = settings.require_groq_credentials()
        except ValueError as exc:
            raise ProviderConfigurationError(str(exc)) from exc
        if client is None:
            try:
                from groq import Groq
            except ImportError as exc:
                raise ProviderConfigurationError(
                    "Install runtime dependencies to use Groq"
                ) from exc
            client = Groq(api_key=api_key, timeout=settings.api_timeout_seconds, max_retries=0)
        self._client = client
        self._model = model

    def resolve_model(self, request: GenerationRequest) -> str:
        return request.model or self._model

    def generate(self, request: GenerationRequest) -> GenerationResult:
        model = self.resolve_model(request)
        arguments: dict[str, Any] = {
            "model": model,
            "messages": [message.model_dump() for message in request.messages],
            "temperature": request.temperature,
            "max_completion_tokens": request.max_tokens,
        }
        if request.seed is not None:
            arguments["seed"] = request.seed
        started = time.perf_counter()
        try:
            response = self._client.chat.completions.create(**arguments)
        except Exception as exc:
            # `from None`: SDK messages can echo request content into tracebacks.
            raise ProviderError(_classify(exc)) from None
        latency_ms = (time.perf_counter() - started) * 1000
        try:
            return self._parse(response, model, latency_ms)
        except Exception:
            raise ProviderError(
                ProviderErrorInfo(
                    kind=ProviderErrorKind.UNKNOWN, message="Groq returned a malformed response"
                )
            ) from None

    def _parse(self, response: Any, model: str, latency_ms: float) -> GenerationResult:
        choice = response.choices[0]
        usage = response.usage
        return GenerationResult(
            provider=self.name,
            requested_model=model,
            model=response.model,
            text=choice.message.content or "",
            finish_reason=choice.finish_reason,
            usage=TokenUsage(
                prompt_tokens=usage.prompt_tokens, completion_tokens=usage.completion_tokens
            )
            if usage
            else None,
            latency_ms=latency_ms,
        )


def _classify(exc: Exception) -> ProviderErrorInfo:
    import groq

    kind, retryable = ProviderErrorKind.UNKNOWN, False
    retry_after = None
    # Order matters: APITimeoutError subclasses APIConnectionError.
    if isinstance(exc, groq.APITimeoutError):
        kind, retryable = ProviderErrorKind.TIMEOUT, True
    elif isinstance(exc, groq.APIConnectionError):
        kind, retryable = ProviderErrorKind.CONNECTION, True
    elif isinstance(exc, groq.RateLimitError):
        kind, retryable = ProviderErrorKind.RATE_LIMIT, True
        retry_after = _retry_after(exc.response.headers.get("retry-after"))
    elif isinstance(exc, groq.AuthenticationError | groq.PermissionDeniedError):
        kind = ProviderErrorKind.AUTHENTICATION
    elif isinstance(exc, groq.NotFoundError):
        kind = ProviderErrorKind.MODEL_UNAVAILABLE
    elif isinstance(exc, groq.BadRequestError | groq.UnprocessableEntityError):
        kind = ProviderErrorKind.INVALID_REQUEST
    elif isinstance(exc, groq.InternalServerError):
        kind, retryable = ProviderErrorKind.SERVER, True
    status = getattr(exc, "status_code", None)
    suffix = f" (HTTP {status})" if status else ""
    return ProviderErrorInfo(
        kind=kind,
        message=f"Groq request failed: {kind.value}{suffix}",
        retryable=retryable,
        retry_after_seconds=retry_after,
    )


def _retry_after(header: str | None) -> float | None:
    try:
        return max(0.0, float(header)) if header is not None else None
    except ValueError:
        return None
