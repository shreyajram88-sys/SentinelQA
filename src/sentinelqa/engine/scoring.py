"""Aggregate case results into run metrics."""

from collections.abc import Sequence

from sentinelqa.domain.evaluation import RunMetrics
from sentinelqa.domain.runs import CaseResult, CaseStatus


def compute_metrics(results: Sequence[CaseResult], evaluator_ids: Sequence[str]) -> RunMetrics:
    total = len(results)
    counts = {status: sum(r.status is status for r in results) for status in CaseStatus}
    passed, failed = counts[CaseStatus.PASSED], counts[CaseStatus.FAILED]
    rates: dict[str, float | None] = {}
    for evaluator_id in evaluator_ids:
        outcomes = [
            bool(score.passed)
            for result in results
            for score in result.scores
            if score.evaluator.evaluator_id == evaluator_id and score.error is None
        ]
        rates[evaluator_id] = sum(outcomes) / len(outcomes) if outcomes else None

    answered = [r.generation for r in results if r.generation.ok]
    tokens = [g.usage.total_tokens for g in answered if g.usage]
    costs = [g.estimated_cost_usd for g in answered if g.estimated_cost_usd is not None]
    # A cache hit records no latency of its own: it says nothing about the model.
    latencies = [g.latency_ms for g in answered if not g.cached]
    categories = [r.error_category or "" for r in results]
    return RunMetrics(
        total=total,
        passed=passed,
        failed=failed,
        errored=counts[CaseStatus.ERRORED],
        provider_errors=sum(c.startswith("provider:") for c in categories),
        evaluator_errors=categories.count("evaluator"),
        render_errors=categories.count("prompt_render"),
        pass_rate=passed / (passed + failed) if passed + failed else None,
        error_rate=counts[CaseStatus.ERRORED] / total if total else 0.0,
        evaluator_pass_rates=rates,
        mean_latency_ms=sum(latencies) / len(latencies) if latencies else None,
        total_tokens=sum(tokens) if answered and len(tokens) == len(answered) else None,
        estimated_cost_usd=sum(costs) if answered and len(costs) == len(answered) else None,
    )
