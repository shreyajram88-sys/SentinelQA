"""Cross-cutting provider controls: cache, budget, rate and concurrency limits, retries."""

import threading
import time
from collections import OrderedDict
from collections.abc import Callable

from tenacity import RetryCallState, Retrying, retry_if_exception, stop_after_attempt

from sentinelqa.budgets.cost_tracker import PriceTable
from sentinelqa.budgets.rate_limiter import RateLimiter
from sentinelqa.budgets.usage_limits import BudgetExceededError, BudgetGuard, estimate_tokens
from sentinelqa.domain.base import content_hash
from sentinelqa.domain.generation import (
    GenerationRequest,
    GenerationResult,
    ProviderErrorInfo,
    ProviderErrorKind,
)
from sentinelqa.providers.base import LLMProvider, ProviderError


class ResilientProvider:
    """Wrap an adapter. `generate` reports failures in the result instead of raising."""

    def __init__(
        self,
        inner: LLMProvider,
        *,
        budget: BudgetGuard | None = None,
        prices: PriceTable | None = None,
        rate_limiter: RateLimiter | None = None,
        max_retries: int = 2,
        max_concurrency: int = 4,
        backoff_seconds: float = 1.0,
        max_backoff_seconds: float = 30.0,
        cache_size: int = 0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.name = inner.name
        self._inner = inner
        self._budget = budget
        self._prices = prices
        self._rate_limiter = rate_limiter
        self._max_retries = max_retries
        self._slots = threading.BoundedSemaphore(max_concurrency)
        self._backoff = backoff_seconds
        self._max_backoff = max_backoff_seconds
        self._cache_size = cache_size
        self._cache: OrderedDict[str, GenerationResult] = OrderedDict()
        self._cache_lock = threading.Lock()
        self._sleep = sleep

    def resolve_model(self, request: GenerationRequest) -> str:
        return self._inner.resolve_model(request)

    def generate(self, request: GenerationRequest) -> GenerationResult:
        model = self.resolve_model(request)
        key = self._cache_key(request, model)
        cached = self._cache_get(key)
        if cached is not None:
            return cached

        attempts = 0

        def attempt() -> GenerationResult:
            nonlocal attempts
            reserved = estimate_tokens(request)
            if self._budget:
                self._budget.reserve(reserved)
            attempts += 1
            used: int | None = 0
            cost: float | None = None
            try:
                if self._rate_limiter:
                    self._rate_limiter.acquire()
                result = self._inner.generate(request)
                used = result.usage.total_tokens if result.usage else None
                cost = result.estimated_cost_usd
                if cost is None and self._prices:
                    cost = self._prices.estimate(result.usage)
                return result.model_copy(update={"estimated_cost_usd": cost})
            finally:
                if self._budget:
                    # Unknown usage keeps the full reservation, so the budget errs low.
                    self._budget.settle(reserved, reserved if used is None else used, cost)

        retrying = Retrying(
            stop=stop_after_attempt(self._max_retries + 1),
            retry=retry_if_exception(self._should_retry),
            wait=self._wait,
            sleep=self._sleep,
            reraise=True,
        )
        try:
            with self._slots:
                result = retrying(attempt)
        except ProviderError as exc:
            return self._failure(model, attempts, exc.info)
        except BudgetExceededError as exc:
            return self._failure(
                model,
                attempts,
                ProviderErrorInfo(kind=ProviderErrorKind.BUDGET_EXCEEDED, message=str(exc)),
            )
        result = result.model_copy(update={"attempts": attempts})
        self._cache_put(key, result)
        return result

    def _should_retry(self, exc: BaseException) -> bool:
        if not isinstance(exc, ProviderError) or not exc.info.retryable:
            return False
        # A long Retry-After means an exhausted quota: fail now instead of stalling the run.
        wait = exc.info.retry_after_seconds
        return wait is None or wait <= self._max_backoff

    def _wait(self, state: RetryCallState) -> float:
        exc = state.outcome.exception() if state.outcome else None
        if isinstance(exc, ProviderError) and exc.info.retry_after_seconds is not None:
            return exc.info.retry_after_seconds
        return float(min(self._backoff * 2 ** (state.attempt_number - 1), self._max_backoff))

    def _failure(self, model: str, attempts: int, info: ProviderErrorInfo) -> GenerationResult:
        return GenerationResult(
            provider=self.name, requested_model=model, attempts=attempts, error=info
        )

    def _cache_key(self, request: GenerationRequest, model: str) -> str | None:
        # Only temperature 0 is cacheable; sampled outputs are meant to vary.
        if self._cache_size < 1 or request.temperature != 0:
            return None
        return content_hash([self.name, model, request.model_dump(mode="json")])

    def _cache_get(self, key: str | None) -> GenerationResult | None:
        if key is None:
            return None
        with self._cache_lock:
            hit = self._cache.get(key)
            if hit is None:
                return None
            self._cache.move_to_end(key)
        return hit.model_copy(
            update={"cached": True, "attempts": 0, "latency_ms": 0.0, "estimated_cost_usd": 0.0}
        )

    def _cache_put(self, key: str | None, result: GenerationResult) -> None:
        if key is None:
            return
        with self._cache_lock:
            self._cache[key] = result
            self._cache.move_to_end(key)
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
