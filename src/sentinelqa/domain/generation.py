"""Provider-neutral request and result models."""

from enum import StrEnum
from typing import Literal

from pydantic import Field

from sentinelqa.domain.base import FrozenModel


class Message(FrozenModel):
    role: Literal["system", "user", "assistant"]
    content: str


class GenerationRequest(FrozenModel):
    messages: tuple[Message, ...] = Field(min_length=1)
    model: str | None = None
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    max_tokens: int = Field(default=1024, ge=1)
    seed: int | None = None

    @classmethod
    def from_text(cls, prompt: str, system: str | None = None) -> "GenerationRequest":
        messages = [Message(role="system", content=system)] if system else []
        messages.append(Message(role="user", content=prompt))
        return cls(messages=tuple(messages))


class TokenUsage(FrozenModel):
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class ProviderErrorKind(StrEnum):
    AUTHENTICATION = "authentication"
    RATE_LIMIT = "rate_limit"
    TIMEOUT = "timeout"
    CONNECTION = "connection"
    SERVER = "server"
    MODEL_UNAVAILABLE = "model_unavailable"
    INVALID_REQUEST = "invalid_request"
    BUDGET_EXCEEDED = "budget_exceeded"
    UNKNOWN = "unknown"


class ProviderErrorInfo(FrozenModel):
    """A sanitized error: the message never contains prompt or response content."""

    kind: ProviderErrorKind
    message: str
    retryable: bool = False
    retry_after_seconds: float | None = Field(default=None, ge=0)


class GenerationResult(FrozenModel):
    provider: str
    requested_model: str
    model: str | None = None  # model identity reported by the provider
    text: str = ""
    finish_reason: str | None = None
    usage: TokenUsage | None = None  # None means the provider did not report it
    latency_ms: float = Field(default=0.0, ge=0)
    attempts: int = Field(default=1, ge=0)
    cached: bool = False
    estimated_cost_usd: float | None = None  # None means unknown, not free
    error: ProviderErrorInfo | None = None

    @property
    def ok(self) -> bool:
        return self.error is None
