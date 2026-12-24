"""Paired statistical methods. Pure functions; nothing here decides a verdict.

Every difference is candidate minus baseline.
"""

import math
from collections.abc import Callable, Sequence
from numbers import Real
from statistics import NormalDist, median
from typing import Any

import numpy as np
from numpy.typing import NDArray

from sentinelqa.domain.statistics import (
    BinaryComparison,
    BootstrapComparison,
    Interval,
    PairedBinaryTable,
    PairedOutcomes,
)

DEFAULT_CONFIDENCE = 0.95
DEFAULT_RESAMPLES = 10_000
DEFAULT_SEED = 20_240_101
DEFAULT_MIN_PAIRS = 10
_BATCH = 500  # bounds the memory used by resampling

_Rows = NDArray[np.int64]
_Floats = NDArray[np.float64]


def mcnemar_exact(baseline_only_pass: int, candidate_only_pass: int) -> float:
    """Two-sided exact McNemar p-value from the two discordant counts.

    Under the null hypothesis each discordant pair is equally likely to fall either way, so the
    counts follow Binomial(n, 0.5). With no discordant pairs there is no evidence: p = 1.
    """
    for count in (baseline_only_pass, candidate_only_pass):
        if type(count) is not int or count < 0:
            raise ValueError("discordant counts must be non-negative integers")
    discordant = baseline_only_pass + candidate_only_pass
    if discordant == 0:
        return 1.0
    # Exact integers until the last step: twice the smaller tail of Binomial(n, 0.5).
    term = tail = 1
    for k in range(min(baseline_only_pass, candidate_only_pass)):
        term = term * (discordant - k) // (k + 1)
        tail += term
    probability: float = 2 * tail / 2**discordant
    return min(1.0, probability)


def newcombe_interval(
    table: PairedBinaryTable, confidence: float = DEFAULT_CONFIDENCE
) -> Interval | None:
    """Newcombe's square-and-add interval (1998, method 10) for candidate minus baseline rate.

    It combines the Wilson intervals of the two rates, allowing for their correlation with a
    continuity-corrected phi coefficient. Returns None when there are no pairs.
    """
    _check_confidence(confidence)
    n = table.pairs
    if n == 0:
        return None
    a, d = table.both_pass, table.both_fail
    b, c = table.candidate_only_pass, table.baseline_only_pass
    new_passes, old_passes = a + b, a + c
    new_rate, old_rate = new_passes / n, old_passes / n
    new_low, new_high = _wilson(new_passes, n, confidence)
    old_low, old_high = _wilson(old_passes, n, confidence)

    marginals = new_passes * (n - new_passes) * old_passes * (n - old_passes)
    phi = 0.0
    if marginals:
        covariance = float(a * d - b * c)
        if covariance > 0:
            covariance = max(covariance - n / 2, 0.0)
        phi = covariance / math.sqrt(marginals)

    def combine(first: float, second: float) -> float:
        return math.sqrt(max(first**2 - 2 * phi * first * second + second**2, 0.0))

    difference = (b - c) / n
    low = difference - combine(new_rate - new_low, old_high - old_rate)
    high = difference + combine(new_high - new_rate, old_rate - old_low)
    return Interval(low=max(low, -1.0), high=min(high, 1.0))


def _wilson(successes: int, n: int, confidence: float) -> tuple[float, float]:
    """Wilson's score interval for one proportion (1927), without a continuity correction."""
    z = -NormalDist().inv_cdf((1 - confidence) / 2)
    rate = successes / n
    scale = 2 * (n + z * z)
    center = (2 * successes + z * z) / scale
    margin = z * math.sqrt(4 * n * rate * (1 - rate) + z * z) / scale
    low = 0.0 if successes == 0 else center - margin
    high = 1.0 if successes == n else center + margin
    return low, high


def _percentile_interval(
    statistic: Callable[[_Rows], _Floats], n: int, confidence: float, resamples: int, seed: int
) -> tuple[float, float]:
    """Percentile bootstrap interval. `statistic` maps rows of drawn positions to one value each.

    NumPy guarantees that the legacy RandomState stream never changes, so a seed gives the same
    interval in every NumPy version. Changing the generator or the batch size changes results.
    """
    generator = np.random.RandomState(seed)
    batches = [
        statistic(generator.randint(0, n, size=(min(_BATCH, resamples - start), n), dtype=np.int64))
        for start in range(0, resamples, _BATCH)
    ]
    values = np.concatenate(batches)
    tail = (1 - confidence) / 2
    return float(np.percentile(values, tail * 100)), float(np.percentile(values, (1 - tail) * 100))


def compare_binary(
    outcomes: PairedOutcomes, confidence: float = DEFAULT_CONFIDENCE
) -> BinaryComparison:
    """Rates, difference, interval and p-value for the usable pairs.

    Excluded cases stay attached in `outcomes`. A caller must look at them before reading a
    higher rate as an improvement. With no usable pairs every statistic is None.
    """
    _check_confidence(confidence)
    table = outcomes.table
    n = table.pairs
    if n == 0:
        return BinaryComparison(
            outcomes=outcomes,
            confidence=confidence,
            baseline_rate=None,
            candidate_rate=None,
            difference=None,
            interval=None,
            p_value=None,
        )
    return BinaryComparison(
        outcomes=outcomes,
        confidence=confidence,
        baseline_rate=(table.both_pass + table.baseline_only_pass) / n,
        candidate_rate=(table.both_pass + table.candidate_only_pass) / n,
        difference=(table.candidate_only_pass - table.baseline_only_pass) / n,
        interval=newcombe_interval(table, confidence),
        p_value=mcnemar_exact(table.baseline_only_pass, table.candidate_only_pass),
    )


def bootstrap_paired(
    baseline: Sequence[float],
    candidate: Sequence[float],
    *,
    confidence: float = DEFAULT_CONFIDENCE,
    resamples: int = DEFAULT_RESAMPLES,
    seed: int = DEFAULT_SEED,
    min_pairs: int = DEFAULT_MIN_PAIRS,
) -> BootstrapComparison:
    """Percentile bootstrap of the mean difference, resampling whole pairs.

    Values must be finite and non-negative (latency, tokens, cost). Below `min_pairs` the
    means are reported without intervals. The relative interval also needs every baseline
    value to be positive, so that no resample divides by zero. The seed makes results
    repeatable; it does not make a small sample any more informative.
    """
    _check_confidence(confidence)
    if resamples < 1 or min_pairs < 2 or seed < 0:
        raise ValueError("resamples must be >= 1, min_pairs >= 2 and seed >= 0")
    old, new = _values(baseline), _values(candidate)
    if len(old) != len(new):
        raise ValueError("paired samples must have the same length")
    settings: dict[str, Any] = {
        "pairs": len(old),
        "confidence": confidence,
        "seed": seed,
        "resamples": resamples,
    }
    if not old:
        return BootstrapComparison(status="no_data", **settings)

    old_mean, new_mean = math.fsum(old) / len(old), math.fsum(new) / len(new)
    difference = math.fsum(n - o for n, o in zip(new, old, strict=True)) / len(old)
    relative = new_mean / old_mean - 1 if old_mean > 0 else None
    point: dict[str, Any] = {
        "baseline_mean": old_mean,
        "candidate_mean": new_mean,
        "mean_difference": difference,
        "relative_difference": relative,
    }
    if len(old) < min_pairs:
        return BootstrapComparison(status="insufficient_data", **settings, **point)

    olds: _Floats = np.array(old, dtype=np.float64)
    news: _Floats = np.array(new, dtype=np.float64)
    differences = news - olds

    def mean_difference(rows: _Rows) -> _Floats:
        found: _Floats = differences[rows].mean(axis=1)
        return found

    def relative_change(rows: _Rows) -> _Floats:
        found: _Floats = news[rows].mean(axis=1) / olds[rows].mean(axis=1) - 1
        return found

    def interval(statistic: Callable[[_Rows], _Floats]) -> Interval:
        low, high = _percentile_interval(statistic, len(old), confidence, resamples, seed)
        return Interval(low=low, high=high)

    return BootstrapComparison(
        status="ok",
        difference_interval=interval(mean_difference),
        relative_interval=interval(relative_change) if min(old) > 0 else None,
        **settings,
        **point,
    )


def bootstrap_median_ratio(
    baseline: Sequence[float],
    candidate: Sequence[float],
    *,
    confidence: float = DEFAULT_CONFIDENCE,
    resamples: int = DEFAULT_RESAMPLES,
    seed: int = DEFAULT_SEED,
) -> tuple[float, Interval]:
    """Median of the per-pair ratios candidate / baseline, minus 1, with a percentile interval.

    It describes the typical case. It does not see a change that affects only a few cases,
    so it says nothing about tail behaviour. Every value must be positive.
    """
    _check_confidence(confidence)
    old, new = _values(baseline), _values(candidate)
    if len(old) != len(new) or len(old) < 2:
        raise ValueError("at least two pairs of equal-length samples are required")
    if min(old) <= 0 or min(new) <= 0:
        raise ValueError("ratios need positive values")
    ratios = [n / o for n, o in zip(new, old, strict=True)]

    sample: _Floats = np.array(ratios, dtype=np.float64)

    def middle(rows: _Rows) -> _Floats:
        found: _Floats = np.median(sample[rows], axis=1)
        return found

    low, high = _percentile_interval(middle, len(ratios), confidence, resamples, seed)
    interval = Interval(low=low - 1, high=high - 1)
    return median(ratios) - 1, interval


def holm_adjust(p_values: Sequence[float]) -> tuple[float, ...]:
    """Holm step-down adjusted p-values, in the order given.

    Compare each adjusted value with the significance level to control the family-wise error
    rate. Pass only the tests that were actually run: unavailable results are not p-values.
    """
    for p in p_values:
        if not _is_number(p) or not 0 <= p <= 1:
            raise ValueError("p-values must be numbers between 0 and 1")
    count = len(p_values)
    adjusted = [0.0] * count
    running = 0.0
    for rank, index in enumerate(sorted(range(count), key=p_values.__getitem__)):
        running = max(running, min(1.0, (count - rank) * p_values[index]))
        adjusted[index] = running
    return tuple(adjusted)


def _values(values: Sequence[float]) -> list[float]:
    for value in values:
        if not _is_number(value) or not math.isfinite(value) or value < 0:
            raise ValueError("measurements must be finite, non-negative numbers")
    return [float(value) for value in values]


def _is_number(value: object) -> bool:
    return isinstance(value, Real) and not isinstance(value, bool)


def _check_confidence(confidence: float) -> None:
    if not 0 < confidence < 1:
        raise ValueError("confidence must be between 0 and 1")
