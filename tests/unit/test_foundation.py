"""Unit tests for configuration, schemas, providers, logging, and app import."""

import logging

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.schemas import HealthResponse
from app.main import app
from core.config import Settings
from core.exceptions import ProviderConfigurationError
from core.logging import configure_logging
from providers.groq_provider import GroqProvider
from providers.mock_provider import MockProvider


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
    assert MockProvider("sample").generate("ignored") == "sample"


def test_health_schema_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        HealthResponse.model_validate({"status": "ok", "unexpected": True})


def test_app_import_and_lightweight_health_endpoint() -> None:
    response = TestClient(app).get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "SentinelQA"}


def test_logging_configuration() -> None:
    configure_logging("WARNING")
    assert logging.getLogger().level == logging.WARNING
