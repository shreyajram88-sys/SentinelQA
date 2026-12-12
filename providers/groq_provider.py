"""Groq adapter foundation; no requests occur during import or construction."""

from core.config import Settings
from core.exceptions import ProviderConfigurationError


class GroqProvider:
    """Lazily configured Groq chat completion adapter."""

    def __init__(self, settings: Settings) -> None:
        try:
            api_key, model = settings.require_groq_credentials()
        except ValueError as exc:
            raise ProviderConfigurationError(str(exc)) from exc
        try:
            from groq import Groq
        except ImportError as exc:
            raise ProviderConfigurationError("Install runtime dependencies to use Groq") from exc
        self._client = Groq(
            api_key=api_key,
            timeout=settings.api_timeout_seconds,
            max_retries=settings.max_retries,
        )
        self._model = model

    def generate(self, prompt: str) -> str:
        """Make one explicitly requested Groq chat completion."""
        result = self._client.chat.completions.create(
            model=self._model,
            messages=[{"role": "user", "content": prompt}],
        )
        content = result.choices[0].message.content
        return content or ""
