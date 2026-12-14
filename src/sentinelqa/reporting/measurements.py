"""Measurement gates and run-level totals, only as far as the stored data supports them.

Gate results are copied from the comparison, which stores no baseline or candidate values. Run
totals are the values each run stored; they are not the paired values a gate measured. A value
that cannot be established is null, never zero.
"""

from typing import Any

from sentinelqa.domain.evaluation import Comparison, MeasurementResult
from sentinelqa.domain.runs import CaseResult, RunRecord

INTERVAL_METHOD = "paired_percentile_bootstrap"
QUANTITY = "relative_increase"
# Tokens and cost cover every successful call, unlike latency.
TOTALS_BASIS = "successful_calls_including_cache_hits"
UNCACHED = "uncached_successful_calls"


def build_measurements(
    comparison: Comparison | None,
    *,
    run: RunRecord | None,
    baseline: RunRecord | None,
    results: list[CaseResult] | None,
    baseline_results: list[CaseResult] | None,
) -> dict[str, Any]:
    missing = "run_not_supplied"
    old = _totals(baseline, baseline_results, missing if comparison else "not_compared")
    new = _totals(run, results, missing)
    return {
        **_gates(comparison, run),
        "run_totals": {
            "baseline": old,
            "candidate": new,
            "latency_comparable": old["latency"]["basis"] == new["latency"]["basis"] == UNCACHED,
        },
    }


def _gates(comparison: Comparison | None, run: RunRecord | None) -> dict[str, Any]:
    """The configured gates and, where the comparison stored them, their results."""
    limits: Any  # metric name to limit; from a stored run record it is untyped JSON
    if comparison:
        limits = comparison.policy.max_relative_increase
    elif run and run.config.policy:
        # A run saves only the gates it was given, so no entry means none.
        limits = run.config.policy.get("max_relative_increase", {})
    else:
        return {"status": "unknown", "reason": None, "gates": None}
    if not limits:
        return {"status": "not_configured", "reason": None, "gates": []}

    analysis = comparison.analysis if comparison else None
    found = {result.metric: result for result in analysis.measurements} if analysis else {}
    reason = None
    if comparison is None:
        status, reason, unmeasured = "not_evaluated", "not_compared", "not_evaluated"
    elif analysis is None:
        status = unmeasured = "unknown"
    elif not found:
        status, reason, unmeasured = "not_evaluated", "comparison_stopped", "not_evaluated"
    else:
        measured = any(result.increase is not None for result in found.values())
        status, unmeasured = "evaluated" if measured else "no_applicable_results", "unknown"
    gates = [_gate(name, limits[name], found.get(name), unmeasured) for name in sorted(limits)]
    return {"status": status, "reason": reason, "gates": gates}


def _gate(
    metric: str, limit: float, result: MeasurementResult | None, missing_status: str
) -> dict[str, Any]:
    gate: dict[str, Any] = {
        "metric": metric,
        "status": missing_status,
        "limit": limit,
        "quantity": QUANTITY,
        "statistic": None,
        "outcome": None,
        "increase": None,
        "interval": None,
        "pairs": None,
        "required_pairs": None,
        "unusable_cases": None,
        "resamples": None,
        "seed": None,
        "detail": None,
    }
    if result is None:
        return gate
    interval = None
    if result.interval:
        interval = {
            "low": result.interval.low,
            "high": result.interval.high,
            "confidence": result.confidence,
            "method": INTERVAL_METHOD,
        }
    return gate | {
        "status": "no_measurement" if result.increase is None else "measured",
        "statistic": result.statistic,
        "outcome": result.outcome,
        "increase": result.increase,
        "interval": interval,
        "pairs": result.pairs,
        "required_pairs": result.required_pairs,
        "unusable_cases": result.unusable_cases,
        "resamples": result.resamples,
        "seed": result.seed,
        "detail": result.detail,
    }


def _totals(
    run: RunRecord | None, results: list[CaseResult] | None, missing: str
) -> dict[str, Any]:
    """What one run stored about itself. `missing` says why there may be no record."""
    absent = missing if run is None else "not_stored"
    metrics = (run.metrics if run else None) or {}
    answered = None
    if results is not None:
        answered = [r.generation for r in results if r.generation.error is None]

    latency = metrics.get("mean_latency_ms")
    reason = None
    if latency is None:
        basis, reason = "unavailable", absent
    elif latency == 0:
        latency, basis, reason = None, "not_measured", "not_measured"
    elif results is None or answered is None:
        basis, reason = "unknown", "results_not_supplied"
    elif len(results) != metrics.get("total"):
        basis, reason = "unknown", "results_incomplete"
    elif any(generation.cached for generation in answered):
        # Earlier versions averaged cache hits in as zeros; the record does not say which did.
        basis, reason = "unknown", "cache_hits_present"
    else:
        basis = UNCACHED

    tokens = metrics.get("total_tokens")
    cost = metrics.get("estimated_cost_usd")
    # A stored total is kept either way; this says when the results could not check it.
    unchecked = None
    if results is None:
        unchecked = "results_not_supplied"
    elif len(results) != metrics.get("total"):
        unchecked = "results_incomplete"
    token_reason = absent if tokens is None else unchecked
    cost_reason = absent if cost is None else unchecked
    # Without stored metrics there is no total for the results to say anything about.
    if metrics and answered and any(generation.usage is None for generation in answered):
        tokens, token_reason = None, "unknown_for_some_calls"
    if (
        metrics
        and answered
        and any(generation.estimated_cost_usd is None for generation in answered)
    ):
        cost, cost_reason = None, "unknown_for_some_calls"
    return {
        "latency": {"mean_ms": latency, "basis": basis, "reason": reason},
        "tokens": {"total": tokens, "basis": TOTALS_BASIS, "reason": token_reason},
        "cost": {"estimated_usd": cost, "basis": TOTALS_BASIS, "reason": cost_reason},
    }
