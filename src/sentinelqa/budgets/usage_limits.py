"""Thread-safe request, token and cost budget."""

import threading

from sentinelqa.core.exceptions import SentinelQAError
from sentinelqa.domain.generation import GenerationRequest


class BudgetExceededError(SentinelQAError):
    """Raised before a call that would exceed the budget."""


REQUESTS_EXHAUSTED = "request budget exhausted"
TOKENS_EXHAUSTED = "token budget exhausted"
COST_EXHAUSTED = "cost budget exhausted"
# The setting that raises each limit.
BUDGET_SETTINGS = {
    REQUESTS_EXHAUSTED: "max_evaluation_requests",
    TOKENS_EXHAUSTED: "evaluation_token_budget",
    COST_EXHAUSTED: "max_cost_usd",
}


def estimate_tokens(request: GenerationRequest) -> int:
    """Rough estimate: about 4 characters per token, plus the full completion limit."""
    return sum(len(m.content) // 4 + 4 for m in request.messages) + request.max_tokens


class BudgetGuard:
    """Reserve before each attempt and settle afterwards, so concurrency cannot overshoot.

    The token limit relies on an estimate until real usage is reported. The cost limit only
    applies when prices are known, and is checked against spend already settled.
    """

    def __init__(
        self, max_requests: int, max_tokens: int, max_cost_usd: float | None = None
    ) -> None:
        self.max_requests = max_requests
        self.max_tokens = max_tokens
        self.max_cost_usd = max_cost_usd
        self.requests = 0
        self.tokens = 0
        self.cost_usd = 0.0
        self._lock = threading.Lock()

    def reserve(self, tokens: int) -> None:
        with self._lock:
            if self.requests >= self.max_requests:
                raise BudgetExceededError(REQUESTS_EXHAUSTED)
            if self.tokens + tokens > self.max_tokens:
                raise BudgetExceededError(TOKENS_EXHAUSTED)
            if self.max_cost_usd is not None and self.cost_usd >= self.max_cost_usd:
                raise BudgetExceededError(COST_EXHAUSTED)
            self.requests += 1
            self.tokens += tokens

    def settle(self, reserved: int, used: int, cost_usd: float | None) -> None:
        with self._lock:
            self.tokens += used - reserved
            self.cost_usd += cost_usd or 0.0
