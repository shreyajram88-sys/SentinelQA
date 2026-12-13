"""Corrected evidence declares a change; unadjusted evidence of a decline withholds a pass.

The pass rate is tested at alpha and the evaluator-and-category family at alpha / 2.
"""

import random
from typing import Any

import pytest
from test_regression_detector import State, errors, fails, judge, passes

from sentinelqa.cli.gate_output import render_comparison
from sentinelqa.domain.evaluation import Comparison
from sentinelqa.domain.runs import Verdict
from sentinelqa.engine.statistics import holm_adjust, mcnemar_exact

PASS, IMPROVEMENT = Verdict.PASS, Verdict.IMPROVEMENT
INCONCLUSIVE, REGRESSION = Verdict.INCONCLUSIVE, Verdict.REGRESSION
Part = tuple[int, int, int]  # newly failing, newly passing, cases in one category


def split(*parts: Part, **policy: Any) -> Comparison:
    old: list[State] = []
    new: list[State] = []
    categories: list[str] = []
    for index, (lost, gained, size) in enumerate(parts):
        rest = size - lost - gained
        old += passes(lost) + fails(gained) + passes(rest)
        new += fails(lost) + passes(gained) + passes(rest)
        categories += [f"c{index}"] * size
    found: Comparison = judge(old, new, categories, **policy)
    return found


# --- the two thresholds ---------------------------------------------------------


def test_raw_and_adjusted_p_values_are_kept_apart() -> None:
    found = split((9, 1, 100), (3, 0, 100))
    assert found.analysis
    a, b = found.analysis.categories
    raw = (mcnemar_exact(9, 1), mcnemar_exact(3, 0))
    assert (a.p_value, b.p_value) == raw
    overall = mcnemar_exact(12, 1)
    family = holm_adjust([overall, *raw])  # the one evaluator, then both categories
    assert [a.adjusted_p_value, b.adjusted_p_value] == [min(1.0, 2 * p) for p in family[1:]]
    rate, evaluator = found.analysis.metrics
    assert rate.p_value == rate.adjusted_p_value == overall  # tested at alpha, not doubled
    assert (evaluator.p_value, evaluator.adjusted_p_value) == (overall, min(1.0, 2 * family[0]))


@pytest.mark.parametrize("level", [0.001, 0.01, 0.05, 0.1])
def test_doubling_is_holm_at_half_the_level(level: float) -> None:
    rng = random.Random(5)
    for _ in range(2000):
        raw = [rng.choice((rng.random(), rng.random() * level, level / 2)) for _ in range(5)]
        holm = holm_adjust(raw)
        doubled = [min(1.0, 2 * p) for p in holm]
        assert [p <= level for p in doubled] == [p <= level / 2 for p in holm]


def test_the_pass_rate_is_still_tested_at_alpha() -> None:
    """Six one-way failures give p = 0.031: below 0.05, above 0.025."""
    found = judge(passes(20), fails(6) + passes(14))
    assert [(d.metric, d.regressed) for d in found.deltas] == [("pass_rate", True), ("e0", False)]


# --- the counterexamples ----------------------------------------------------------


@pytest.mark.parametrize("level", [0.05, 0.01])
def test_another_failure_in_the_same_category_cannot_produce_a_pass(level: float) -> None:
    before = split((13, 4, 100), (0, 25, 1900), significance_level=level)
    after = split((14, 4, 100), (0, 25, 1900), significance_level=level)
    assert (before.verdict, after.verdict) == (INCONCLUSIVE, INCONCLUSIVE)


@pytest.mark.parametrize(("level", "first"), [(0.05, REGRESSION), (0.01, INCONCLUSIVE)])
def test_failures_in_another_category_cannot_produce_a_pass(level: float, first: Verdict) -> None:
    before = split((9, 1, 100), (0, 30, 500), significance_level=level)
    after = split((9, 1, 100), (15, 30, 500), significance_level=level)
    assert (before.verdict, after.verdict) == (first, INCONCLUSIVE)


def test_three_categories_of_different_sizes_cannot_produce_a_pass() -> None:
    before = split((9, 1, 100), (0, 30, 500), (0, 4, 40))
    after = split((9, 1, 100), (15, 30, 500), (2, 4, 40))
    assert PASS not in (before.verdict, after.verdict)


def test_the_blocking_reason_gives_both_p_values() -> None:
    found = split((14, 4, 100), (0, 25, 1900))
    assert found.inconclusive_causes == ("not_significant",)
    assert found.reasons[0].startswith("category 'c0' fell from 96.0% to 86.0%")
    assert "unadjusted p = 0.0309 is at or below 0.05" in found.reasons[0]
    assert "adjusted p = 0.124, not at the configured level 0.05" in found.reasons[0]


# --- improvement safeguards -------------------------------------------------------


def test_no_improvement_while_a_category_has_declined_on_raw_evidence() -> None:
    for lost in (0, 10):  # the second change adds failures elsewhere
        found = split((6, 0, 200), (0, 60, 500), (lost, 10, 100))
        assert found.verdict is PASS
        assert any("category 'c0' fell significantly" in r for r in found.reasons)


def evaluator_decline(e2_gains_kept: bool) -> Comparison:
    """e0 improves clearly; e1 loses 6 of 400, raw p = 0.031; e2 may lose its own gains."""
    old: list[State] = [(False, True, True)] * 60 + [(True, True, False)] * 10
    new: list[State] = [(True, True, True)] * 60 + [(True, True, e2_gains_kept)] * 10
    old += [(True, True, True)] * 330
    new += [(True, False, True)] * 6 + [(True, True, True)] * 324
    found: Comparison = judge(old, new)
    return found


@pytest.mark.parametrize("e2_gains_kept", [True, False])
def test_no_improvement_while_an_evaluator_has_declined_on_raw_evidence(
    e2_gains_kept: bool,
) -> None:
    found = evaluator_decline(e2_gains_kept)
    assert found.verdict is PASS
    assert any("no improvement is claimed: e1 fell" in r for r in found.reasons)


def test_an_improvement_with_no_decline_is_still_reported() -> None:
    assert split((0, 30, 100), (0, 30, 100)).verdict is IMPROVEMENT


# --- monotonicity -------------------------------------------------------------------

SEVERITY = {IMPROVEMENT: 0, PASS: 1, INCONCLUSIVE: 2, REGRESSION: 3}


@pytest.mark.parametrize("seed", range(6))
def test_worsening_results_never_improve_the_verdict(seed: int) -> None:
    """One candidate result at a time fails a case, fails one evaluator, or errors.

    The only step allowed in a more favourable direction is REGRESSION to INCONCLUSIVE. This
    samples the property; it does not prove it.
    """
    rng = random.Random(seed)
    for _ in range(5):
        old: list[State] = []
        new: list[State] = []
        categories: list[str] = []
        for index in range(rng.choice((1, 3, 4))):
            size = rng.choice((20, 100))
            lost = rng.choice((0, 3, 6, 9))
            gained = rng.choice((0, 2, 8))
            old += [(False, False)] * gained + [(True, True)] * (size - gained)
            new += [(True, True)] * gained + [(False, False)] * lost
            new += [(True, True)] * (size - gained - lost)
            categories += [f"c{index}"] * size
        policy: dict[str, Any] = {
            "significance_level": rng.choice((0.001, 0.01, 0.05, 0.1)),
            "max_error_rate": 1.0,
        }
        previous = judge(old, new, categories, **policy).verdict
        for case in rng.sample(range(len(new)), 15):
            if new[case] != (True, True):
                continue
            new[case] = rng.choice(((False, False), (False, True), (True, False), "E"))
            current = judge(old, new, categories, **policy).verdict
            allowed = (previous, current) == (REGRESSION, INCONCLUSIVE)
            assert SEVERITY[current] >= SEVERITY[previous] or allowed
            previous = current


@pytest.mark.parametrize(("errored", "failed", "verdict"), [(6, 0, INCONCLUSIVE), (4, 2, PASS)])
def test_observing_an_errored_case_is_information_not_worsening(
    errored: int, failed: int, verdict: Verdict
) -> None:
    """The documented exception: with a loose tolerance, error to failure can lift a block."""
    new = errors(errored) + fails(failed) + passes(500 - errored - failed)
    found = judge(passes(500), new, ["a"] * 100 + ["b"] * 400, max_error_rate=0.2,
                  max_pass_rate_drop=0.2, max_metric_drop=0.2)  # fmt: skip
    assert found.verdict is verdict


# --- command line -------------------------------------------------------------------


def explained(found: Comparison) -> str:
    return "\n".join(render_comparison(found, 2))


def test_the_header_states_both_thresholds_and_each_row_both_p_values() -> None:
    output = explained(split((14, 4, 100), (0, 25, 1900), significance_level=0.01))
    assert (
        "categories (regression beyond 5.0% if adjusted p <= 0.01; inconclusive beyond 5.0% "
        "if unadjusted p <= 0.05, or beyond 10.0% regardless):"
    ) in output
    assert "c0: 96.0% -> 86.0%, n=100, excluded 0, p 0.0309, adjusted p 0.124" in output
    assert "pass_rate: " in output and ", p " in output
    assert output.isascii()


@pytest.mark.parametrize("categories", [["a"] * 20, ["a", "b"] * 10])
@pytest.mark.parametrize("level", [0.01, 0.05])
def test_an_early_stop_states_no_category_rule(categories: list[str], level: float) -> None:
    found = judge(passes(20), passes(20), categories, min_cases=100, significance_level=level)
    output = explained(found)
    assert found.verdict is INCONCLUSIVE
    assert "category" not in output and "categories" not in output
