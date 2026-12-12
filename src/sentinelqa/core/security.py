"""Shared security helpers. PII redaction policy is implemented in security/."""

from typing import Any


def redact_secret_fields(values: dict[str, Any]) -> dict[str, Any]:
    """Return a shallow copy with common credential fields masked."""
    secret_names = {"api_key", "groq_api_key", "authorization", "password", "token"}
    return {
        key: "[REDACTED]" if key.lower() in secret_names else value for key, value in values.items()
    }
