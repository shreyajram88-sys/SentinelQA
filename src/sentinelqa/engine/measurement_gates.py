"""Opt-in gates on latency, tokens and cost. Lower is better for all three.

A gate blocks when it cannot be evaluated: missing data never passes. A faster or cheaper run
can only pass, never count as an improvement.
"""

import math
from collections import Counter

from sentinelqa.domain.evaluation import MeasurementResult, RegressionPolicy
from sentinelqa.domain.statistics import CaseMatching, Interval, Metric, PairedMeasurements
from sentinelqa.engine.pairing import paired_measurements
from sentinelqa.engine.statistics import (
    DEFAULT_RESAMPLES,
    DEFAULT_SEED,
    bootstrap_median_ratio,
    bootstrap_paired,
)

MIN_PAIRS = 30  # percentile intervals covered poorly with fewer in simulation
_TAIL_DRAWS = 50  # keeps enough resamples beyond each bound at strict levels
_EPSILON = 1e-9


def evaluate_gates(matching: CaseMatching, policy: RegressionPolicy) -> list[MeasurementResult]:
    """One result per configured gate, Bonferroni-corrected across the gates."""
    limits = policy.max_relative_increase
    if not limits:
        return []
    level = policy.significance_level / len(limits)
    resamples = max(DEFAULT_RESAMPLES, math.ceil(_TAIL_DRAWS / level))
    required = max(policy.min_cases, MIN_PAIRS)
    return [
        _gate(matching, Metric(name), limits[name], 1 - level, resamples, required)
        for name in sorted(limits)
    ]


def _gate(
    matching: CaseMatching,
    metric: Metric,
    limit: float,
    confidence: float,
    resamples: int,
    required: int,
) -> MeasurementResult:
    data = paired_measurements(matching, metric)
    latency = metric is Metric.LATENCY_MS
    pairs = len(data.case_ids)
    unusable = len(matching.cases) - pairs

    def result(
        outcome: str,
        detail: str,
        increase: float | None = None,
        interval: Interval | None = None,
    ) -> MeasurementResult:
        return MeasurementResult.model_validate(
            {
                "metric": metric.value,
                "statistic": "median_ratio" if latency else "mean_ratio",
                "limit": limit,
                "outcome": outcome,
                "detail": f"{metric.value}: {detail}",
                "pairs": pairs,
                "required_pairs": required,
                "unusable_cases": unusable,
                "confidence": confidence,
                "resamples": resamples,
                "seed": DEFAULT_SEED,
                "increase": increase,
                "interval": interval,
            }
        )

    if unusable:
        return result(
            "inconclusive",
            f"{unusable} of {len(matching.cases)} case(s) have no usable pair ({_reasons(data)})",
        )
    if pairs < required:
        return result("inconclusive", f"only {pairs} usable pairs; {required} are required")
    if latency and min(data.baseline + data.candidate) <= 0:
        return result("inconclusive", "a zero latency leaves no ratio to measure")
    if not latency and min(data.baseline) <= 0:
        return result("inconclusive", "a zero baseline value leaves no ratio to measure")

    if latency:
        increase, interval = bootstrap_median_ratio(
            data.baseline, data.candidate, confidence=confidence, resamples=resamples
        )
    else:
        found = bootstrap_paired(
            data.baseline, data.candidate, confidence=confidence, resamples=resamples
        )
        assert found.relative_difference is not None and found.relative_interval is not None
        increase, interval = found.relative_difference, found.relative_interval

    kind = "median per-case change" if latency else "change in the mean"
    text = (
        f"{kind} {increase:+.1%}, {confidence:.2%} interval {interval.low:+.1%} to "
        f"{interval.high:+.1%}, allowed +{limit:.1%}"
    )
    if increase > limit + _EPSILON:
        if interval.low > _EPSILON:
            return result("regression", text, increase, interval)
        return result(
            "inconclusive", f"{text}; the increase is not established", increase, interval
        )
    if interval.high > limit + _EPSILON:
        return result(
            "pass", f"{text}; an increase beyond the limit is not ruled out", increase, interval
        )
    return result("pass", text, increase, interval)


def _reasons(data: PairedMeasurements) -> str:
    cases = Counter(reason for _, reason in {(e.case_id, e.reason) for e in data.excluded})
    return ", ".join(f"{reason}: {count}" for reason, count in sorted(cases.items()))
