"""Category policy, unevaluated passing cases, offsetting limit and improvement guard."""

from typing import Any

import pytest
from test_regression_detector import State, errors, fails, judge, passes

from sentinelqa.cli.gate_output import render_comparison
from sentinelqa.domain.evaluation import Comparison, RegressionPolicy
from sentinelqa.domain.runs import Verdict

PASS, INCONCLUSIVE, REGRESSION = Verdict.PASS, Verdict.INCONCLUSIVE, Verdict.REGRESSION


def hit(size: int, lost: int, rest: int | None = None, **policy: float):  # type: ignore[no-untyped-def]
    """One category of `size` cases loses `lost`; a much larger one does not change."""
    rest = max(19 * size, 100) if rest is None else rest
    old = passes(size + rest)
    new = fails(lost) + passes(size + rest - lost)
    return judge(old, new, ["hit"] * size + ["rest"] * rest, **policy)


# --- category policy ----------------------------------------------------------


@pytest.mark.parametrize(
    ("size", "lost", "verdict"),
    [
        (2, 0, PASS), (2, 1, INCONCLUSIVE),
        (4, 0, PASS), (4, 1, INCONCLUSIVE),
        (8, 0, PASS), (8, 1, INCONCLUSIVE),
        (10, 1, PASS), (10, 2, INCONCLUSIVE),  # exactly 10% does not block
        (20, 1, PASS), (20, 2, PASS), (20, 3, INCONCLUSIVE),
        (50, 5, PASS), (50, 6, INCONCLUSIVE),
        (200, 10, PASS), (200, 11, REGRESSION),  # exactly 5%, then confirmed beyond it
        (500, 25, PASS), (500, 26, REGRESSION),
    ],
)  # fmt: skip
def test_category_sizes_and_boundaries(size: int, lost: int, verdict: Verdict) -> None:
    assert hit(size, lost).verdict is verdict


@pytest.mark.parametrize(
    ("level", "verdict"),
    [(0.1, REGRESSION), (0.05, REGRESSION), (0.01, INCONCLUSIVE), (0.001, INCONCLUSIVE)],
)
def test_no_level_turns_a_category_collapse_into_a_pass(level: float, verdict: Verdict) -> None:
    found = hit(8, 8, rest=92, significance_level=level, max_pass_rate_drop=0.1,
                max_metric_drop=0.1)  # fmt: skip
    assert found.verdict is verdict
    if verdict is INCONCLUSIVE:
        assert "not at the configured level" in found.reasons[0]


def test_an_explicit_category_tolerance_replaces_both_limits() -> None:
    assert hit(200, 16).verdict is REGRESSION  # 8%, confirmed, beyond the inherited 5%
    loose = hit(200, 16, category_max_drop=0.1)
    assert loose.verdict is PASS
    assert any(r.startswith("warning: category 'hit' fell") for r in loose.reasons)
    assert hit(20, 1).verdict is PASS
    assert hit(20, 1, category_max_drop=0.0).verdict is INCONCLUSIVE
    assert hit(8, 2, category_max_drop=0.3).verdict is PASS


def test_the_unconfirmed_limit_follows_a_looser_pass_rate_tolerance() -> None:
    assert hit(20, 3).verdict is INCONCLUSIVE
    assert hit(20, 3, max_pass_rate_drop=0.2, max_metric_drop=0.2).verdict is PASS


# --- unevaluated passing cases --------------------------------------------------


def unevaluated(total: int, errored: int, **policy: float) -> Verdict:
    policy.setdefault("max_error_rate", 1.0)
    found = judge(passes(total), errors(errored) + passes(total - errored), **policy)
    return Verdict(found.verdict)


@pytest.mark.parametrize(("errored", "verdict"), [(9, PASS), (10, PASS), (11, INCONCLUSIVE)])
def test_default_unevaluated_boundary(errored: int, verdict: Verdict) -> None:
    assert unevaluated(200, errored) is verdict


@pytest.mark.parametrize("tolerance", [0.05, 0.2, 1.0])
def test_loose_tolerances_do_not_loosen_the_default(tolerance: float) -> None:
    found = unevaluated(200, 11, max_pass_rate_drop=tolerance, max_metric_drop=tolerance)
    assert found is INCONCLUSIVE


@pytest.mark.parametrize(("errored", "verdict"), [(2, PASS), (3, INCONCLUSIVE)])
def test_a_stricter_tolerance_tightens_the_default(errored: int, verdict: Verdict) -> None:
    found = unevaluated(200, errored, max_pass_rate_drop=0.01, max_metric_drop=0.01)
    assert found is verdict


@pytest.mark.parametrize(("errored", "verdict"), [(3, PASS), (4, PASS), (5, INCONCLUSIVE)])
def test_an_explicit_limit_of_ten_percent(errored: int, verdict: Verdict) -> None:
    found = unevaluated(40, errored, max_unevaluated_passing_rate=0.1,
                        max_pass_rate_drop=0.1, max_metric_drop=0.1)  # fmt: skip
    assert found is verdict


@pytest.mark.parametrize(("errored", "verdict"), [(4, PASS), (5, INCONCLUSIVE)])
def test_an_explicit_limit_is_independent_of_the_tolerance(errored: int, verdict: Verdict) -> None:
    """Ten gains keep the worst case above zero, so only the explicit limit can block."""
    old = passes(30) + fails(10)
    new = errors(errored) + passes(40 - errored)
    found = judge(old, new, max_error_rate=1.0, max_unevaluated_passing_rate=0.1)
    assert found.verdict is verdict


def test_the_worst_case_check_still_applies_with_an_explicit_limit() -> None:
    assert unevaluated(40, 4, max_unevaluated_passing_rate=0.1) is INCONCLUSIVE


def test_a_zero_limit_blocks_one_unevaluated_case() -> None:
    assert unevaluated(200, 1) is PASS
    assert unevaluated(200, 1, max_unevaluated_passing_rate=0.0) is INCONCLUSIVE


# --- offsetting limit -------------------------------------------------------------


def churn(lost: int, limit: float | None) -> Verdict:
    """40 cases; `lost` newly fail and as many newly pass."""
    old = passes(40 - lost) + fails(lost)
    new = fails(lost) + passes(40 - lost)
    policy = {} if limit is None else {"max_newly_failing_rate": limit}
    return Verdict(judge(old, new, **policy).verdict)


@pytest.mark.parametrize(
    ("lost", "limit", "verdict"),
    [
        (10, None, PASS),
        (1, 0.0, INCONCLUSIVE),
        (1, 0.05, PASS),
        (2, 0.05, PASS),  # exactly the limit
        (3, 0.05, INCONCLUSIVE),
    ],
)
def test_offsetting_limit(lost: int, limit: float | None, verdict: Verdict) -> None:
    assert churn(lost, limit) is verdict


def test_offsetting_limit_counts_unevaluated_cases_and_yields_to_regression() -> None:
    old: list[State] = passes(40)
    found = judge(old, fails(1) + errors(2) + passes(37), max_error_rate=1.0,
                  max_newly_failing_rate=0.05, max_unevaluated_passing_rate=1.0)  # fmt: skip
    assert "offsetting_changes" in found.inconclusive_causes
    worse = judge(old, fails(10) + passes(30), max_newly_failing_rate=0.0)
    assert worse.verdict is REGRESSION


# --- improvement guard ------------------------------------------------------------


def test_no_improvement_beside_a_significant_drop_inside_tolerance() -> None:
    old: list[State] = [(False, True)] * 40 + [(True, True)] * 60
    new: list[State] = [(True, True)] * 40 + [(True, False)] * 12 + [(True, True)] * 48
    found = judge(old, new, metric_max_drop={"e1": 0.2})
    assert found.verdict is PASS
    assert any("no improvement is claimed: e1 fell significantly" in r for r in found.reasons)


def test_no_improvement_while_a_category_is_unresolved() -> None:
    cats = ["b"] * 30 + ["a"] * 4 + ["b"] * 66
    old = fails(30) + passes(70)
    new = passes(30) + fails(3) + passes(67)
    assert judge(old, new, cats).verdict is INCONCLUSIVE


def test_a_clean_improvement_is_still_reported() -> None:
    assert judge(fails(30) + passes(70), passes(100)).verdict is Verdict.IMPROVEMENT


def test_new_fields_are_saved_only_when_set() -> None:
    saved = RegressionPolicy(category_max_drop=0.1, max_newly_failing_rate=0.0).model_dump()
    assert saved["category_max_drop"] == 0.1 and saved["max_newly_failing_rate"] == 0.0
    assert "max_unevaluated_passing_rate" not in saved


# --- excluded cases beside a category drop that only warns -------------------------

SEVERITY = {PASS: 0, INCONCLUSIVE: 1, REGRESSION: 2}


def partly_excluded(lost: int, errored: int = 2, hidden: int = 0, **policy: float) -> Comparison:
    """Category `a` (40 cases) beside clean `b` (400).

    In `a`, `errored` cases passed before and now error, `hidden` cases errored before and now
    fail, and `lost` cases newly fail.
    """
    old = errors(hidden) + passes(440 - hidden)
    new = fails(hidden) + errors(errored) + fails(lost) + passes(440 - hidden - errored - lost)
    policy.setdefault("max_error_rate", 0.2)
    found: Comparison = judge(old, new, ["a"] * 40 + ["b"] * 400, **policy)
    return found


@pytest.mark.parametrize(
    ("lost", "verdict"),
    [(0, PASS), (1, INCONCLUSIVE), (2, INCONCLUSIVE), (3, INCONCLUSIVE), (4, INCONCLUSIVE)],
)
def test_more_failures_never_lift_the_worst_case_block(lost: int, verdict: Verdict) -> None:
    found = partly_excluded(lost)
    assert found.verdict is verdict
    if 1 <= lost <= 3:  # 4 of 38 is beyond the unconfirmed limit and blocks on its own
        assert found.inconclusive_causes == ("excluded_cases",)


@pytest.mark.parametrize(
    "case",
    [
        {},
        {"errored": 0, "hidden": 6},
        {"errored": 12, "max_unevaluated_passing_rate": 1.0},
        {"max_unevaluated_passing_rate": 0.2},
        {"category_max_drop": 0.2},
        {"significance_level": 0.01},
    ],
)
def test_severity_never_falls_as_failures_rise(case: dict[str, Any]) -> None:
    found = [partly_excluded(lost, **case).verdict for lost in range(15)]
    severity = [SEVERITY[verdict] for verdict in found]
    assert severity == sorted(severity)
    assert found[-1] is not PASS


@pytest.mark.parametrize("lost", [1, 2])
def test_a_permissive_unevaluated_limit_keeps_the_worst_case_check(lost: int) -> None:
    found = partly_excluded(lost, errored=12, max_unevaluated_passing_rate=1.0)
    assert found.verdict is INCONCLUSIVE
    assert any("excluded cases could hide" in reason for reason in found.reasons)


@pytest.mark.parametrize(("lost", "verdict"), [(4, INCONCLUSIVE), (10, REGRESSION)])
def test_a_blocking_decline_is_reported_without_the_worst_case(lost: int, verdict: Verdict) -> None:
    found = partly_excluded(lost)  # 4: unconfirmed but beyond 10%; 10: confirmed
    assert found.verdict is verdict
    assert found.reasons[0].startswith("category 'a' fell")
    assert not any("excluded cases could hide" in r for r in found.reasons if "'a'" in r)


def test_the_worst_case_block_survives_more_than_one_other_category() -> None:
    old = passes(440)
    new = errors(2) + fails(2) + passes(436)
    cats = ["a"] * 40 + ["b"] * 200 + ["c"] * 200
    assert judge(old, new, cats, max_error_rate=0.2).verdict is INCONCLUSIVE


# --- command line explanation -------------------------------------------------------


def explained(found: Comparison) -> str:
    return "\n".join(render_comparison(found, 0))


@pytest.mark.parametrize("policy", [{}, {"category_max_drop": 0.0}])
def test_one_category_shows_no_category_threshold(policy: dict[str, float]) -> None:
    found = judge(passes(100), fails(2) + passes(98), significance_level=0.01, **policy)
    assert found.verdict is PASS
    output = explained(found)
    assert "categories (only one: the overall pass-rate rule covers it):" in output
    assert "x: 100.0% -> 98.0%" in output
    assert "regardless" not in output and "category evidence" not in output


def test_several_categories_show_their_thresholds() -> None:
    found = judge(passes(100), passes(100), ["a", "b"] * 50, category_max_drop=0.0,
                  significance_level=0.01)  # fmt: skip
    output = explained(found)
    assert "categories (regression beyond 0.0% if adjusted p <= 0.01; inconclusive" in output
    assert "if unadjusted p <= 0.05, or beyond 0.0% regardless" in output
    assert "a: 100.0% -> 100.0%, n=50, excluded 0, p 1, adjusted p 1" in output
    assert "category evidence" not in output


def test_an_evaluator_limit_is_not_shown_as_the_pass_rate_limit() -> None:
    found = judge(passes(100), errors(1) + passes(99), metric_max_drop={"e0": 0.0},
                  max_error_rate=0.1)  # fmt: skip
    assert any("e0: 1 of 100" in r and "allowed 0.0%" in r for r in found.reasons)
    output = explained(found)
    assert "pass-rate unevaluated limit 5.0%" in output
    assert "unevaluated passing 5.0%" not in output
