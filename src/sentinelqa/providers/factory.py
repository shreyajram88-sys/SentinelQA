"""Build the configured provider. There is deliberately no fallback between providers."""

from sentinelqa.budgets.cost_tracker import PriceTable
from sentinelqa.budgets.rate_limiter import RateLimiter
from sentinelqa.budgets.usage_limits import BudgetGuard
from sentinelqa.core.config import Settings
from sentinelqa.core.exceptions import ProviderConfigurationError
from sentinelqa.providers.base import LLMProvider
from sentinelqa.providers.groq_provider import GroqProvider
from sentinelqa.providers.mock_provider import MockProvider
from sentinelqa.providers.ollama_provider import OllamaProvider
from sentinelqa.providers.resilient import ResilientProvider


def build_provider(
    settings: Settings, name: str | None = None, *, mock: MockProvider | None = None
) -> ResilientProvider:
    """Return a wrapped provider with a fresh budget (one per evaluation run)."""
    name = name or settings.provider
    inner: LLMProvider
    prices = None
    if name == "mock":
        inner = mock or MockProvider()
    elif name == "groq":
        inner = GroqProvider(settings)
        prices = PriceTable.from_settings(settings)
    elif name == "ollama":
        inner = OllamaProvider(settings)
    else:
        raise ProviderConfigurationError(f"unknown provider: {name}")
    budget = None
    if settings.cost_protection_enabled:
        budget = BudgetGuard(
            max_requests=settings.max_evaluation_requests,
            max_tokens=settings.evaluation_token_budget,
            max_cost_usd=settings.max_cost_usd,
        )
    rate = settings.requests_per_minute
    return ResilientProvider(
        inner,
        budget=budget,
        prices=prices,
        rate_limiter=RateLimiter(rate) if rate else None,
        max_retries=settings.max_retries,
        max_concurrency=settings.max_concurrent_requests,
        backoff_seconds=settings.retry_backoff_seconds,
        max_backoff_seconds=settings.retry_max_backoff_seconds,
        cache_size=settings.cache_size,
    )
