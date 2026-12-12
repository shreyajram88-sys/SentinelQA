import threading
import time
from typing import Any

from sentinelqa.budgets.cost_tracker import PriceTable
from sentinelqa.budgets.rate_limiter import RateLimiter
from sentinelqa.budgets.usage_limits import BudgetGuard
from sentinelqa.domain.generation import (
    GenerationRequest,
    GenerationResult,
    ProviderErrorInfo,
    ProviderErrorKind,
)
from sentinelqa.providers.base import ProviderError
from sentinelqa.providers.mock_provider import MockProvider
from sentinelqa.providers.resilient import ResilientProvider

REQUEST = GenerationRequest.from_text("hello world")


def error(
    kind: ProviderErrorKind = ProviderErrorKind.SERVER,
    retryable: bool = True,
    retry_after: float | None = None,
) -> ProviderError:
    return ProviderError(
        ProviderErrorInfo(
            kind=kind, message=kind.value, retryable=retryable, retry_after_seconds=retry_after
        )
    )


class Scripted(MockProvider):
    """Raise the scripted errors in order, then behave like the mock."""

    def __init__(self, *failures: ProviderError) -> None:
        super().__init__("ok")
        self.failures = list(failures)
        self.calls = 0

    def generate(self, request: GenerationRequest) -> GenerationResult:
        self.calls += 1
        if self.failures:
            raise self.failures.pop(0)
        return super().generate(request)


def wrap(inner: MockProvider, **options: Any) -> tuple[ResilientProvider, list[float]]:
    waits: list[float] = []
    return ResilientProvider(inner, sleep=waits.append, **options), waits


def test_retries_with_exponential_backoff() -> None:
    provider, waits = wrap(Scripted(error(), error()), max_retries=2)
    result = provider.generate(REQUEST)
    assert result.ok and result.attempts == 3
    assert waits == [1.0, 2.0]


def test_gives_up_after_the_retry_limit() -> None:
    inner = Scripted(error(), error(), error())
    provider, _ = wrap(inner, max_retries=1)
    result = provider.generate(REQUEST)
    assert not result.ok and result.attempts == 2 and inner.calls == 2


def test_non_retryable_errors_are_not_retried() -> None:
    inner = Scripted(error(ProviderErrorKind.AUTHENTICATION, retryable=False))
    provider, waits = wrap(inner)
    result = provider.generate(REQUEST)
    assert result.error and result.error.kind is ProviderErrorKind.AUTHENTICATION
    assert inner.calls == 1 and waits == []


def test_honours_short_retry_after_and_fails_fast_on_long_one() -> None:
    short = error(ProviderErrorKind.RATE_LIMIT, retry_after=7)
    provider, waits = wrap(Scripted(short))
    assert provider.generate(REQUEST).ok
    assert waits == [7]

    inner = Scripted(error(ProviderErrorKind.RATE_LIMIT, retry_after=3600))
    provider, waits = wrap(inner)
    assert not provider.generate(REQUEST).ok
    assert inner.calls == 1 and waits == []


def test_request_budget_counts_retries() -> None:
    inner = Scripted(error(), error())
    provider, _ = wrap(inner, budget=BudgetGuard(2, 100_000), max_retries=5)
    result = provider.generate(REQUEST)
    assert result.error and result.error.kind is ProviderErrorKind.BUDGET_EXCEEDED
    assert inner.calls == 2


def test_token_budget_blocks_before_calling_and_settles_actual_usage() -> None:
    inner = Scripted()
    provider, _ = wrap(inner, budget=BudgetGuard(10, 100))
    assert not provider.generate(REQUEST).ok
    assert inner.calls == 0

    budget = BudgetGuard(10, 5000)
    provider, _ = wrap(Scripted(), budget=budget)
    provider.generate(REQUEST)
    assert budget.tokens == 3  # two prompt words and one completion word


def test_cost_estimate_and_cost_budget() -> None:
    class Unpriced(MockProvider):
        def generate(self, request: GenerationRequest) -> GenerationResult:
            return super().generate(request).model_copy(update={"estimated_cost_usd": None})

    budget = BudgetGuard(10, 100_000, max_cost_usd=2.0)
    provider, _ = wrap(Unpriced("a b"), budget=budget, prices=PriceTable(500_000, 500_000))
    assert provider.generate(REQUEST).estimated_cost_usd == 2.0
    blocked = provider.generate(REQUEST)
    assert blocked.error and blocked.error.message == "cost budget exhausted"


def test_cache_applies_only_to_temperature_zero() -> None:
    inner = Scripted()
    provider, _ = wrap(inner, cache_size=1)
    provider.generate(REQUEST)
    hit = provider.generate(REQUEST)
    assert hit.cached and hit.attempts == 0 and inner.calls == 1

    sampled = REQUEST.model_copy(update={"temperature": 0.7})
    provider.generate(sampled)
    provider.generate(sampled)
    assert inner.calls == 3

    provider.generate(GenerationRequest.from_text("other"))  # evicts the first entry
    assert not provider.generate(REQUEST).cached


def test_concurrency_is_bounded() -> None:
    active = peak = 0
    lock = threading.Lock()

    def slow(_: GenerationRequest) -> str:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.02)
        with lock:
            active -= 1
        return "ok"

    provider = ResilientProvider(MockProvider(responder=slow), max_concurrency=2)
    threads = [threading.Thread(target=provider.generate, args=(REQUEST,)) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert peak == 2


def test_rate_limiter_spaces_calls() -> None:
    waits: list[float] = []
    limiter = RateLimiter(30, clock=lambda: 100.0, sleep=waits.append)
    for _ in range(3):
        limiter.acquire()
    assert waits == [2.0, 4.0]
