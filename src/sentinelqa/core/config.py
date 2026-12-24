"""Central environment configuration. Secrets are never included in repr output."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables and an optional .env file."""

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", env_ignore_empty=True, extra="ignore"
    )

    app_env: str = "development"
    database_url: str = "sqlite:///./data/sentinelqa.db"
    database_pool_size: int = 5
    database_pool_timeout_seconds: float = 30.0
    log_level: str = "INFO"
    log_format: str = "json"
    groq_api_key: SecretStr | None = None
    groq_model: str | None = None
    api_timeout_seconds: float = 30.0
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str | None = None
    ollama_timeout_seconds: float = 300.0  # the first call also loads the model
    max_retries: int = 2
    max_concurrent_requests: int = 4
    evaluation_token_budget: int = 20_000
    max_evaluation_requests: int = 100
    cost_protection_enabled: bool = True
    provider: Literal["mock", "groq", "ollama"] = "mock"
    requests_per_minute: int | None = Field(default=None, ge=1)
    retry_backoff_seconds: float = Field(default=1.0, ge=0)
    retry_max_backoff_seconds: float = Field(default=30.0, ge=0)
    cache_size: int = Field(default=1000, ge=0)
    max_cost_usd: float | None = Field(default=None, ge=0)
    groq_input_cost_per_million: float | None = Field(default=None, ge=0)
    groq_output_cost_per_million: float | None = Field(default=None, ge=0)
    store_response_content: bool = False
    redact_pii: bool = False

    @field_validator("log_format")
    @classmethod
    def normalize_log_format(cls, value: str) -> str:
        normalized = value.lower()
        if normalized not in {"json", "console"}:
            raise ValueError("log_format must be json or console")
        return normalized

    @field_validator("log_level")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        normalized = value.upper()
        if normalized not in {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}:
            raise ValueError("log_level must be a standard Python logging level")
        return normalized

    @field_validator(
        "api_timeout_seconds", "ollama_timeout_seconds", "database_pool_timeout_seconds"
    )
    @classmethod
    def positive_timeouts(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("timeout settings must be greater than zero")
        return value

    @field_validator(
        "max_concurrent_requests",
        "database_pool_size",
        "evaluation_token_budget",
        "max_evaluation_requests",
    )
    @classmethod
    def positive_limits(cls, value: int) -> int:
        if value < 1:
            raise ValueError("request and budget limits must be positive")
        return value

    @field_validator("max_retries")
    @classmethod
    def nonnegative_retries(cls, value: int) -> int:
        if value < 0:
            raise ValueError("max_retries cannot be negative")
        return value

    def require_groq_credentials(self) -> tuple[str, str]:
        """Validate Groq settings at live-provider execution time."""
        if self.groq_api_key is None or not self.groq_api_key.get_secret_value().strip():
            raise ValueError("GROQ_API_KEY is required for live Groq requests")
        if not self.groq_model:
            raise ValueError("GROQ_MODEL must be configured for live Groq requests")
        return self.groq_api_key.get_secret_value(), self.groq_model


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
