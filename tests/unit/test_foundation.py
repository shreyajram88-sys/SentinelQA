"""Unit tests for configuration, schemas, providers, logging, and app import."""

import asyncio
import logging

import httpx
import pytest
from pydantic import ValidationError

from sentinelqa.api.main import app
from sentinelqa.api.schemas import HealthResponse
from sentinelqa.core.config import Settings
from sentinelqa.core.exceptions import ProviderConfigurationError
from sentinelqa.core.logging import configure_logging
from sentinelqa.domain.generation import GenerationRequest
from sentinelqa.providers.groq_provider import GroqProvider
from sentinelqa.providers.mock_provider import MockProvider


def test_configuration_defaults_and_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_MODEL", raising=False)
    settings = Settings(_env_file=None)
    assert settings.app_env == "test"
    assert settings.groq_api_key is None


def test_missing_groq_credentials_fail_only_when_live_provider_is_created() -> None:
    settings = Settings(_env_file=None, groq_api_key=None, groq_model=None)
    with pytest.raises(ProviderConfigurationError, match="GROQ_API_KEY"):
        GroqProvider(settings)


def test_mock_provider_initializes_without_credentials() -> None:
    result = MockProvider("sample").generate(GenerationRequest.from_text("ignored"))
    assert result.ok and result.text == "sample"


def test_health_schema_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        HealthResponse.model_validate({"status": "ok", "unexpected": True})


def test_app_import_and_lightweight_health_endpoint() -> None:
    async def get_health() -> httpx.Response:
        # The app is called in process, without a server. Starlette's TestClient does the same
        # but warns that its use of httpx is deprecated in favour of a package we do not install.
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.get("/health")

    response = asyncio.run(get_health())
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "SentinelQA"}


def test_logging_configuration() -> None:
    configure_logging("WARNING")
    assert logging.getLogger().level == logging.WARNING
