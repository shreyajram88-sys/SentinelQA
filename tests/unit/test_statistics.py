import math

import pytest
from pydantic import ValidationError

from sentinelqa.core.exceptions import ConflictError
from sentinelqa.domain.generation import (
    GenerationResult,
    ProviderErrorInfo,
    ProviderErrorKind,
    TokenUsage,
)
from sentinelqa.domain.runs import CaseResult, EvaluatorRef, Score
from sentinelqa.domain.statistics import (
    Metric,
    Observation,
    PairedBinaryTable,
    PairedOutcomes,
)
from sentinelqa.engine.pairing import match_cases, paired_measurements, paired_outcomes
from sentinelqa.engine.statistics import (
    _wilson,
    bootstrap_median_ratio,
    bootstrap_paired,
    compare_binary,
    holm_adjust,
    mcnemar_exact,
    newcombe_interval,
)

ERROR = ProviderErrorInfo(kind=ProviderErrorKind.SERVER, message="down")


def case(
    case_id: str,
    passed: bool | None = True,
    *,
    category: str = "general",
    latency: float = 10.0,
    cost: float | None = 0.001,
    tokens: int | None = 20,
    cached: bool = False,
    score_error: str | None = None,
) -> CaseResult:
    """`passed=None` is a provider error."""
    if passed is None:
        generation = GenerationResult(provider="mock", requested_model="m", error=ERROR)
        return CaseResult(case_id=case_id, category=category, generation=generation)
    usage = None if tokens is None else TokenUsage(prompt_tokens=tokens, completion_tokens=0)
    generation = GenerationResult(
        provider="mock",
        requested_model="m",
        latency_ms=latency,
        estimated_cost_usd=cost,
        usage=usage,
        cached=cached,
    )
    score = Score(
        evaluator=EvaluatorRef(evaluator_id="e", version="1"),
        value=float(passed),
        passed=passed,
        error=score_error,
    )
    return CaseResult(case_id=case_id, category=category, generation=generation, scores=(score,))


def table(both: int = 0, lost: int = 0, gained: int = 0, neither: int = 0) -> PairedBinaryTable:
    return PairedBinaryTable(
        both_pass=both,
        baseline_only_pass=lost,
        candidate_only_pass=gained,
        both_fail=neither,
    )


# --- matching ---------------------------------------------------------------


def test_identical_case_sets_pair_by_id_not_by_position() -> None:
    old = [case("b", False), case("a", True)]
    new = [case("a", False), case("b", True)]
    matching = match_cases(old, new)
    assert matching.complete and [c.case_id for c in matching.cases] == ["a", "b"]
    assert paired_outcomes(matching).table == table(lost=1, gained=1)


def test_unmatched_cases_are_listed_and_never_counted() -> None:
    matching = match_cases(
        [case("a"), case("only_old")],
        [case("a"), case("only_new")],
        expected=dict.fromkeys(["a", "only_old", "only_new", "nowhere"], "general"),
    )
    assert not matching.complete
    found = paired_outcomes(matching)
    assert found.table == table(both=1) and not found.complete
    assert {(e.case_id, e.baseline, e.candidate) for e in found.excluded} == {
        ("only_old", Observation.PASSED, Observation.MISSING),
        ("only_new", Observation.MISSING, Observation.PASSED),
        ("nowhere", Observation.MISSING, Observation.MISSING),
    }


def test_errors_cannot_inflate_the_candidate() -> None:
    """The candidate errors exactly where the baseline failed."""
    old = [case(f"c{i}", i >= 6) for i in range(20)]
    new = [case(f"c{i}", None if i < 6 else True) for i in range(20)]
    result = compare_binary(paired_outcomes(match_cases(old, new)))
    assert (result.difference, result.baseline_rate, result.candidate_rate) == (0.0, 1.0, 1.0)
    assert result.p_value == 1.0
    assert len(result.outcomes.excluded) == 6
    assert all(e.candidate is Observation.ERRORED for e in result.outcomes.excluded)
    assert all(e.baseline is Observation.FAILED for e in result.outcomes.excluded)


def test_evaluator_and_category_slices() -> None:
    old = [case("a", category="x"), case("b", category="y"), case("c", category="y")]
    new = [
        case("a", False, category="x"),
        case("b", None, category="y"),
        case("c", True, category="y", score_error="boom"),
    ]
    matching = match_cases(old, new)
    assert paired_outcomes(matching, category="x").table == table(lost=1)
    slice_y = paired_outcomes(matching, evaluator_id="e", category="y")
    assert slice_y.table.pairs == 0
    assert [e.candidate for e in slice_y.excluded] == [Observation.ERRORED] * 2
    unknown = paired_outcomes(matching, evaluator_id="nope", category="x")
    assert unknown.excluded[0].baseline is Observation.UNSCORED


@pytest.mark.parametrize(
    ("old", "new", "expected", "message"),
    [
        ([case("a"), case("a")], [case("a")], None, "baseline results repeat"),
        ([case("a")], [case("a"), case("a")], None, "candidate results repeat"),
        ([case("a", category="x")], [case("a", category="y")], None, "conflicting categories"),
        ([case("a")], [case("a")], {"a": "other"}, "conflicting categories"),
        ([case("a")], [case("z")], {"a": "general"}, "outside the dataset"),
    ],
)
def test_incompatible_input_is_rejected(old, new, expected, message) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ConflictError, match=message):
        match_cases(old, new, expected=expected)


def test_empty_input() -> None:
    matching = match_cases([], [])
    assert matching.complete and matching.cases == ()
    result = compare_binary(paired_outcomes(matching))
    assert (result.difference, result.interval, result.p_value) == (None, None, None)
    assert paired_measurements(matching, Metric.LATENCY_MS).case_ids == ()


def test_measurements_record_why_a_case_is_missing() -> None:
    old = [case("ok"), case("err"), case("hit"), case("nocost", cost=None), case("gone")]
    new = [case("ok", latency=5), case("err", None), case("hit", cached=True), case("nocost")]
    matching = match_cases(old, new)

    latency = paired_measurements(matching, Metric.LATENCY_MS)
    assert (latency.case_ids, latency.baseline, latency.candidate) == (
        ("nocost", "ok"),
        (10.0, 10.0),
        (10.0, 5.0),
    )
    assert {(e.case_id, e.side, e.reason) for e in latency.excluded} == {
        ("err", "candidate", "errored"),
        ("hit", "candidate", "cached"),
        ("gone", "candidate", "missing"),
    }
    cost = paired_measurements(matching, Metric.COST_USD)
    assert cost.case_ids == ("ok",)
    assert ("nocost", "baseline", "unknown") in {
        (e.case_id, e.side, e.reason) for e in cost.excluded
    }
    # a cached response still has its recorded token count
    assert paired_measurements(matching, Metric.TOTAL_TOKENS).case_ids == ("hit", "nocost", "ok")
    unknown = match_cases([case("a", tokens=None)], [case("a")])
    assert paired_measurements(unknown, Metric.TOTAL_TOKENS).excluded[0].reason == "unknown"


# --- McNemar ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("lost", "gained", "p"),
    [
        (0, 0, 1.0),
        (1, 0, 1.0),
        (5, 0, 0.0625),
        (0, 5, 0.0625),
        (6, 0, 0.03125),
        (5, 5, 1.0),
        (1, 9, 22 / 1024),
        (11, 0, 2 / 2048),
    ],
)
def test_mcnemar_known_values(lost: int, gained: int, p: float) -> None:
    assert mcnemar_exact(lost, gained) == pytest.approx(p)


def test_mcnemar_matches_the_binomial_sum() -> None:
    for lost in range(9):
        for gained in range(9):
            n = lost + gained
            tail = sum(math.comb(n, i) for i in range(min(lost, gained) + 1)) / 2**n
            assert mcnemar_exact(lost, gained) == pytest.approx(min(1.0, 2 * tail) if n else 1.0)


@pytest.mark.parametrize("bad", [-1, 1.5, True, "1"])
def test_mcnemar_rejects_invalid_counts(bad: object) -> None:
    with pytest.raises(ValueError):
        mcnemar_exact(bad, 1)  # type: ignore[arg-type]


# --- Newcombe ---------------------------------------------------------------

Z = 1.959963984540054


def reference_interval(a: int, b: int, c: int, d: int) -> tuple[float, float]:
    """Direct transcription of Fagerland et al.'s R reference (contingencytables package).

    Their table is [[a, b], [c, d]] and their difference is (row 1 rate) - (column 1 rate).
    """

    def wilson(x: int, n: int) -> tuple[float, float]:
        p = x / n
        centre = (p + Z * Z / (2 * n)) / (1 + Z * Z / n)
        half = Z * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n)) / (1 + Z * Z / n)
        return centre - half, centre + half

    n = a + b + c + d
    p1, p2 = (a + b) / n, (a + c) / n
    (l1, u1), (l2, u2) = wilson(a + b, n), wilson(a + c, n)
    psi = 0.0
    if all((a + b, c + d, a + c, b + d)):
        determinant = float(a * d - b * c)
        if determinant > n / 2:
            determinant -= n / 2
        elif determinant >= 0:
            determinant = 0
        psi = determinant / math.sqrt((a + b) * (c + d) * (a + c) * (b + d))
    lower = (p1 - p2) - math.sqrt((p1 - l1) ** 2 + (u2 - p2) ** 2 - 2 * psi * (p1 - l1) * (u2 - p2))
    upper = (p1 - p2) + math.sqrt((p2 - l2) ** 2 + (u1 - p1) ** 2 - 2 * psi * (p2 - l2) * (u1 - p1))
    return lower, upper


@pytest.mark.parametrize(
    "cells",
    [
        (1, 1, 7, 12),  # Bentur et al. 2009
        (59, 6, 16, 80),  # Cavo et al. 2012
        (10, 5, 5, 0),  # negative determinant
        (5, 1, 1, 5),  # determinant above n/2
        (2, 3, 1, 2),  # determinant between 0 and n/2
        (16, 0, 0, 0),
        (0, 0, 0, 16),
        (0, 16, 0, 0),
        (1, 0, 0, 0),
    ],
)
def test_newcombe_matches_the_reference(cells: tuple[int, int, int, int]) -> None:
    a, b, c, d = cells
    # their first proportion is our candidate, so b is "candidate only"
    found = newcombe_interval(table(both=a, gained=b, lost=c, neither=d))
    assert found is not None
    low, high = reference_interval(a, b, c, d)
    assert (found.low, found.high) == pytest.approx((max(low, -1), min(high, 1)), abs=1e-9)
    assert -1 <= found.low <= (b - c) / sum(cells) <= found.high <= 1


def test_newcombe_direction_and_boundaries() -> None:
    worse = compare_binary(PairedOutcomes(table=table(both=20, lost=10)))
    better = compare_binary(PairedOutcomes(table=table(both=20, gained=10)))
    assert worse.difference == pytest.approx(-1 / 3) and better.difference == pytest.approx(1 / 3)
    assert worse.interval and worse.interval.high < 0
    assert better.interval and better.interval.low > 0
    assert (better.interval.low, better.interval.high) == pytest.approx(
        (-worse.interval.high, -worse.interval.low)
    )
    same = newcombe_interval(table(both=16))
    assert same and same.low == pytest.approx(-same.high)
    assert same.high == pytest.approx(Z * Z / (16 + Z * Z))  # 1 - Wilson lower bound of 16/16
    assert newcombe_interval(table()) is None


def test_more_confidence_gives_a_wider_interval() -> None:
    cells = table(both=10, lost=4, gained=1, neither=5)
    narrow, wide = newcombe_interval(cells, 0.8), newcombe_interval(cells, 0.99)
    assert narrow and wide and wide.low < narrow.low < narrow.high < wide.high


@pytest.mark.parametrize("confidence", [0, 1, -0.5, 95, float("nan")])
def test_invalid_confidence(confidence: float) -> None:
    with pytest.raises(ValueError):
        newcombe_interval(table(both=1), confidence)


@pytest.mark.parametrize("value", [-1, 1.5, True])
def test_table_rejects_invalid_counts(value: object) -> None:
    with pytest.raises(ValidationError):
        PairedBinaryTable(both_pass=value)  # type: ignore[arg-type]


# --- bootstrap --------------------------------------------------------------

BASE = [100.0, 120, 90, 110, 130, 95, 105, 115, 125, 85, 100, 110]


def test_bootstrap_is_repeatable_and_seed_dependent() -> None:
    new = [v * (0.7 + 0.05 * (i % 5)) for i, v in enumerate(BASE)]
    first = bootstrap_paired(BASE, new)
    assert first == bootstrap_paired(BASE, new)
    other = bootstrap_paired(BASE, new, seed=1)
    assert other.seed == 1 and other.difference_interval != first.difference_interval


@pytest.mark.parametrize(("factor", "sign"), [(0.5, -1), (1.5, 1)])
def test_bootstrap_direction(factor: float, sign: int) -> None:
    result = bootstrap_paired(BASE, [v * factor for v in BASE])
    assert result.status == "ok" and result.pairs == 12
    assert result.relative_difference == pytest.approx(factor - 1)
    assert result.mean_difference == pytest.approx(sum(BASE) / 12 * (factor - 1))
    assert result.difference_interval and result.relative_interval
    for found, estimate in (
        (result.difference_interval, result.mean_difference),
        (result.relative_interval, result.relative_difference),
    ):
        assert estimate is not None and found.low - 1e-9 <= estimate <= found.high + 1e-9
        assert found.low * sign > 0 and found.high * sign > 0


def test_bootstrap_resamples_pairs_not_independent_samples() -> None:
    """A constant shift has no variance between pairs, however much the cases differ."""
    result = bootstrap_paired(BASE, [v + 5 for v in BASE])
    assert result.difference_interval
    assert (result.difference_interval.low, result.difference_interval.high) == (5.0, 5.0)
    equal = bootstrap_paired(BASE, BASE)
    assert equal.difference_interval
    assert (equal.mean_difference, equal.difference_interval.low) == (0.0, 0.0)


def test_bootstrap_interval_is_close_to_the_normal_approximation() -> None:
    old = [100.0] * 200
    new = [100.0 + (i % 21) for i in range(200)]
    result = bootstrap_paired(old, new)
    mean = sum(n - 100 for n in new) / 200
    spread = math.sqrt(sum((n - 100 - mean) ** 2 for n in new) / 199 / 200)
    assert result.difference_interval
    assert result.difference_interval.low == pytest.approx(mean - Z * spread, abs=0.1)
    assert result.difference_interval.high == pytest.approx(mean + Z * spread, abs=0.1)


def test_bootstrap_zero_baselines() -> None:
    zeros = bootstrap_paired([0.0] * 12, [1.0] * 12)
    assert zeros.mean_difference == 1 and zeros.difference_interval
    assert zeros.relative_difference is None and zeros.relative_interval is None
    partly = bootstrap_paired([0.0] + [10.0] * 11, [5.0] * 12)
    assert partly.relative_difference is not None and partly.relative_interval is None


def test_bootstrap_with_too_little_data() -> None:
    empty = bootstrap_paired([], [])
    assert (empty.status, empty.pairs, empty.mean_difference) == ("no_data", 0, None)
    few = bootstrap_paired([1.0] * 9, [2.0] * 9)
    assert (few.status, few.mean_difference) == ("insufficient_data", 1.0)
    assert few.difference_interval is None and few.relative_interval is None


@pytest.mark.parametrize("bad", [-1.0, float("nan"), float("inf"), None, True, "3"])
def test_bootstrap_rejects_invalid_values(bad: object) -> None:
    with pytest.raises(ValueError):
        bootstrap_paired([1.0, 2.0], [1.0, bad])  # type: ignore[list-item]


@pytest.mark.parametrize("options", [{"resamples": 0}, {"min_pairs": 1}, {"seed": -1}])
def test_bootstrap_rejects_invalid_settings(options: dict[str, int]) -> None:
    with pytest.raises(ValueError):
        bootstrap_paired([1.0, 2.0], [1.0, 2.0], **options)


def test_bootstrap_rejects_unequal_lengths() -> None:
    with pytest.raises(ValueError, match="same length"):
        bootstrap_paired([1.0], [1.0, 2.0])


# --- Holm -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "adjusted"),
    [
        ([], []),
        ([0.04], [0.04]),
        ([0.01, 0.04, 0.03, 0.005], [0.03, 0.06, 0.06, 0.02]),
        ([0.005, 0.01, 0.03, 0.04], [0.02, 0.03, 0.06, 0.06]),
        ([0.0, 1.0], [0.0, 1.0]),
        ([0.5, 0.6], [1.0, 1.0]),
        ([0.02, 0.02, 0.02], [0.06, 0.06, 0.06]),
    ],
)
def test_holm_known_values(raw: list[float], adjusted: list[float]) -> None:
    assert holm_adjust(raw) == pytest.approx(tuple(adjusted))


@pytest.mark.parametrize("bad", [-0.1, 1.1, float("nan"), None, True])
def test_holm_rejects_invalid_values(bad: object) -> None:
    with pytest.raises(ValueError):
        holm_adjust([0.5, bad])  # type: ignore[list-item]


# --- Reference values recorded from SciPy 1.18.1 ----------------------------
# binomtest and bootstrap(method="percentile", batch=500, random_state=seed) gave these numbers
# before the project stopped using SciPy. A change in them can change verdicts.

OLD = [120.0, 95.5, 210.25, 180.0, 99.0, 143.75, 160.0, 88.5, 134.0, 205.5, 171.0, 110.25]
NEW = [131.0, 97.0, 260.5, 175.5, 120.0, 150.25, 190.0, 86.0, 149.5, 240.0, 169.0, 128.75]


def near(low: float, high: float) -> object:
    return pytest.approx((low, high), rel=1e-12, abs=1e-12)


@pytest.mark.parametrize(
    ("lost", "gained", "p"),
    [
        (1, 8, 0.0390625),
        (10, 25, 0.016673847800120715),
        (300, 380, 0.0024248687076999045),
        (1200, 1000, 2.1817026407914546e-05),
    ],
)
def test_mcnemar_matches_scipy(lost: int, gained: int, p: float) -> None:
    assert mcnemar_exact(lost, gained) == pytest.approx(p, rel=1e-10)


@pytest.mark.parametrize(
    ("successes", "n", "confidence", "low", "high"),
    [
        (0, 16, 0.95, 0.0, 0.1936076805344365),
        (16, 16, 0.95, 0.8063923194655637, 1.0),
        (3, 10, 0.95, 0.10779126740630102, 0.6032218525388546),
        (81, 263, 0.95, 0.2552885198782742, 0.36620957698280004),
        (250, 1000, 0.99, 0.21645462945665608, 0.28684095299504736),
    ],
)
def test_wilson_matches_scipy(
    successes: int, n: int, confidence: float, low: float, high: float
) -> None:
    assert _wilson(successes, n, confidence) == near(low, high)


def test_bootstrap_difference_and_relative_intervals_match_scipy() -> None:
    found = bootstrap_paired(OLD, NEW)
    assert found.difference_interval and found.relative_interval
    difference, relative = found.difference_interval, found.relative_interval
    assert (difference.low, difference.high) == near(6.125, 24.520833333333332)
    assert (relative.low, relative.high) == near(0.044834723143989716, 0.1595072661470148)


def test_bootstrap_with_a_partial_last_batch_matches_scipy() -> None:
    found = bootstrap_paired(OLD, NEW, confidence=0.9, resamples=1234, seed=7)
    assert found.difference_interval and found.relative_interval
    difference, relative = found.difference_interval, found.relative_interval
    assert (difference.low, difference.high) == near(8.115624999999998, 23.041666666666668)
    assert (relative.low, relative.high) == near(0.059516608817654346, 0.15105626430758415)


def test_bootstrap_median_ratio_matches_scipy() -> None:
    ratio, interval = bootstrap_median_ratio(OLD, NEW)
    assert ratio == pytest.approx(0.1036691542288557)
    assert (interval.low, interval.high) == near(0.0020054499249870794, 0.177691605839416)


# --- published results ------------------------------------------------------


def test_newcombe_matches_a_published_result() -> None:
    """Airway reactivity before and after stem cell transplantation (Bentur et al. 2009).

    Limits as printed for MOVER-NW in the `ratesci` R package's "Paired contrasts" vignette.
    """
    found = newcombe_interval(table(both=1, gained=1, lost=7, neither=12))
    assert found is not None
    assert (round(found.low, 4), round(found.high, 4)) == (-0.5069, -0.0256)


def test_mcnemar_matches_a_published_result() -> None:
    """The table (21, 9, 2, 12) in the `exact2x2` R package's exact McNemar vignette."""
    assert round(mcnemar_exact(9, 2), 5) == 0.06543
