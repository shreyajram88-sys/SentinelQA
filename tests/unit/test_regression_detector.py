"""Exclusion safeguards, offsetting changes and the multiple-testing family.

Cases are written per side as "P" (passed), "F" (failed), "E" (provider error), or as a tuple
with one outcome per evaluator, where None means that evaluator itself errored.
"""

from collections.abc import Sequence
from datetime import UTC, datetime

import pytest

from sentinelqa.domain.evaluation import Baseline, Comparison, RegressionPolicy
from sentinelqa.domain.generation import GenerationResult, ProviderErrorInfo, ProviderErrorKind
from sentinelqa.domain.runs import (
    CaseResult,
    EvaluatorRef,
    RunConfig,
    RunRecord,
    RunStatus,
    Score,
    Verdict,
)
from sentinelqa.engine.regression_detector import compare
from sentinelqa.engine.scoring import compute_metrics
from sentinelqa.engine.statistics import holm_adjust, mcnemar_exact

State = str | tuple[bool | None, ...]
OK = GenerationResult(provider="mock", requested_model="m")
BROKEN = GenerationResult(
    provider="mock",
    requested_model="m",
    error=ProviderErrorInfo(kind=ProviderErrorKind.SERVER, message="down"),
)


def result(number: int, state: State, category: str) -> CaseResult:
    case_id = f"c{number:03}"
    if state == "E":
        return CaseResult(case_id=case_id, category=category, generation=BROKEN)
    flags = (state == "P",) if isinstance(state, str) else state
    scores = tuple(
        Score(
            evaluator=EvaluatorRef(evaluator_id=f"e{k}", version="1"),
            value=float(bool(flag)),
            passed=flag,
            error="boom" if flag is None else None,
        )
        for k, flag in enumerate(flags)
    )
    return CaseResult(case_id=case_id, category=category, generation=OK, scores=scores)


def judge(
    old: Sequence[State],
    new: Sequence[State | None],
    categories: Sequence[str] | None = None,
    **policy: float,
) -> Comparison:
    """`None` in `new` leaves that case out of the candidate run."""
    categories = categories or ["x"] * len(old)
    width = next((len(s) for s in [*old, *new] if isinstance(s, tuple)), 1)
    runs, results = [], []
    for name, states in (("old", old), ("new", new)):
        rows = [result(i, s, categories[i]) for i, s in enumerate(states) if s is not None]
        metrics = compute_metrics(rows, [f"e{k}" for k in range(width)])
        config = RunConfig(
            dataset_name="d",
            dataset_hash="h",
            prompt_name="p",
            prompt_hash="h",
            provider="mock",
            model="m",
        )
        runs.append(
            RunRecord(
                run_id=name,
                config=config,
                status=RunStatus.COMPLETED,
                created_at=datetime.now(UTC),
                metrics=metrics.model_dump(mode="json"),
            )
        )
        results.append(rows)
    return compare(
        Baseline(name="b", run_id="old"),
        runs[0],
        runs[1],
        results[0],
        results[1],
        RegressionPolicy.model_validate(policy),
    )


def passes(count: int) -> list[State]:
    return ["P"] * count


def fails(count: int) -> list[State]:
    return ["F"] * count


def errors(count: int) -> list[State]:
    return ["E"] * count


def blocking(found: Comparison) -> list[str]:
    return [r for r in found.reasons if not r.startswith("warning:")]


# --- I-1: categories ----------------------------------------------------------

A4_B96 = ["a"] * 4 + ["b"] * 96


def test_a_category_that_now_only_errors_is_inconclusive() -> None:
    found = judge(passes(100), errors(4) + passes(96), A4_B96, max_error_rate=0.05)
    assert found.verdict is Verdict.INCONCLUSIVE
    assert found.inconclusive_causes == ("excluded_cases",)
    assert blocking(found) == ["category 'a': could not be compared, all 4 case(s) were excluded"]
    assert found.analysis
    a = found.analysis.categories[0]
    assert (a.pairs, a.excluded, a.difference, a.adjusted_p_value) == (0, 4, None, None)


@pytest.mark.parametrize("before", ["F", "E"])
def test_a_category_without_pairs_never_disappears(before: str) -> None:
    old = [before] * 4 + passes(96)
    found = judge(old, errors(4) + passes(96), A4_B96, max_error_rate=0.05)
    assert found.verdict is Verdict.INCONCLUSIVE
    assert "category 'a': could not be compared" in found.reasons[0]


def test_errors_above_the_run_limit_stop_first() -> None:
    found = judge(passes(100), errors(4) + passes(96), A4_B96, max_error_rate=0.03)
    assert found.inconclusive_causes == ("execution_errors",)


def test_a_mixed_category_within_tolerance_passes_with_a_warning() -> None:
    cats = ["a"] * 40 + ["b"] * 40
    old = passes(30) + fails(10) + passes(40)
    new = passes(30) + fails(9) + errors(1) + passes(40)  # the error had failed before
    found = judge(old, new, cats, max_error_rate=0.05)
    assert found.verdict is Verdict.PASS
    assert any("1 case(s) excluded" in r for r in found.reasons)


def test_a_mixed_category_beyond_tolerance_blocks() -> None:
    cats = ["a"] * 10 + ["b"] * 90
    new = errors(1) + passes(99)
    found = judge(passes(8) + fails(2) + passes(90), new, cats, max_error_rate=0.05)
    assert found.verdict is Verdict.INCONCLUSIVE
    assert blocking(found) == [
        "category 'a': 1 of 10 case(s) passed before and were not evaluated by the candidate "
        "(10.0%, allowed 5.0%)"
    ]


def test_another_category_improving_cannot_hide_a_regression() -> None:
    cats = ["a"] * 10 + ["b"] * 30
    found = judge(passes(10) + fails(30), fails(10) + passes(30), cats)
    assert found.verdict is Verdict.REGRESSION
    assert found.reasons[0].startswith("category 'a' fell from 100.0% to 0.0%")
    assert found.deltas[0].delta == 0.5 and not found.deltas[0].regressed


# --- I-2: unevaluated candidate cases are not netted against gains -------------


def test_gains_do_not_cancel_new_candidate_errors() -> None:
    found = judge(passes(14) + fails(6), errors(5) + passes(15), max_error_rate=0.25)
    assert found.verdict is Verdict.INCONCLUSIVE
    assert found.inconclusive_causes == ("excluded_cases",)
    assert "pass_rate: 5 of 20 case(s) passed before" in found.reasons[0]
    assert found.analysis and found.analysis.metrics[0].worst_case_difference == 0.05


def test_missing_candidate_cases_are_not_netted_either() -> None:
    new: list[State | None] = [None] * 5 + passes(15)
    found = judge(passes(14) + fails(6), new, max_error_rate=0.25)
    assert found.inconclusive_causes == ("missing_cases",)


@pytest.mark.parametrize(
    ("errored", "verdict"),
    [
        (1, Verdict.PASS),
        (2, Verdict.PASS),
        (3, Verdict.INCONCLUSIVE),
        (4, Verdict.INCONCLUSIVE),
        (5, Verdict.INCONCLUSIVE),
    ],
)
def test_tolerance_boundary(errored: int, verdict: Verdict) -> None:
    """40 cases: the default unevaluated limit is 5% even with a 10% tolerance. Ten gains."""
    old = passes(30) + fails(10)
    new = errors(errored) + passes(40 - errored)
    found = judge(old, new, max_error_rate=0.2, max_pass_rate_drop=0.1, max_metric_drop=0.1)
    assert found.verdict is verdict  # never an improvement, despite ten newly passing cases


@pytest.mark.parametrize(
    ("old", "new", "verdict"),
    [
        (passes(14) + fails(6), passes(14) + errors(6), Verdict.PASS),  # failed before
        (errors(1) + passes(19), errors(1) + passes(19), Verdict.PASS),  # both, one
        (errors(3) + passes(17), errors(3) + passes(17), Verdict.INCONCLUSIVE),  # both, three
        (errors(3) + passes(17), passes(20), Verdict.PASS),  # baseline only
        (errors(3) + passes(17), fails(3) + passes(17), Verdict.INCONCLUSIVE),
    ],
)
def test_other_error_patterns(old: list[State], new: list[State], verdict: Verdict) -> None:
    assert judge(old, new, max_error_rate=0.5).verdict is verdict


def test_evaluator_errors_are_not_netted() -> None:
    old: Sequence[State] = [(True,)] * 14 + [(False,)] * 6
    new: Sequence[State] = [(None,)] * 5 + [(True,)] * 15
    found = judge(old, new, max_error_rate=0.25)
    assert found.verdict is Verdict.INCONCLUSIVE
    assert any(r.startswith("e0: 5 of 20 case(s) passed before") for r in found.reasons)


# --- I-3: offsetting changes ----------------------------------------------------


def test_balanced_churn_in_an_unchanged_total_warns_only() -> None:
    old = passes(40) + fails(10) + passes(50)
    new = fails(10) + passes(90)
    found = judge(old, new)
    assert found.verdict is Verdict.PASS and not found.inconclusive_causes
    assert any("10 case(s) newly fail and 10 newly pass (20.0% of 100" in r for r in found.reasons)


def test_a_net_regression_with_some_churn_is_still_a_regression() -> None:
    found = judge(passes(40) + fails(2), fails(12) + passes(30))
    assert found.verdict is Verdict.REGRESSION
    assert any("12 case(s) newly fail and 2 newly pass" in r for r in found.reasons)


def test_error_safeguards_still_apply_alongside_churn() -> None:
    old = passes(20) + fails(5) + passes(15)
    new = fails(5) + passes(20) + errors(5) + passes(10)
    found = judge(old, new, max_error_rate=0.2)
    assert found.verdict is Verdict.INCONCLUSIVE
    assert found.inconclusive_causes == ("excluded_cases",)


# --- I-4: one family for evaluators and categories ------------------------------


def adjusted(found: Comparison) -> dict[str, float]:
    assert found.analysis
    values = {m.metric: m.adjusted_p_value for m in found.analysis.metrics}
    for c in found.analysis.categories:
        if c.adjusted_p_value is not None:
            values[f"category {c.category}"] = c.adjusted_p_value
    return values


def test_evaluators_and_categories_share_one_holm_family() -> None:
    # two evaluators, both flip on the first 8 cases; categories a (those 8), b and c
    old: Sequence[State] = [(True, True)] * 30
    new: Sequence[State] = [(False, False)] * 8 + [(True, True)] * 22
    found = judge(old, new, ["a"] * 8 + ["b"] * 11 + ["c"] * 11)
    raw = mcnemar_exact(8, 0)
    family = holm_adjust([raw, raw, raw, 1.0, 1.0])  # e0, e1, a, b, c
    values = adjusted(found)
    assert [values[k] for k in ("e0", "e1", "category a", "category b", "category c")] == [
        min(1.0, 2 * p) for p in family
    ]
    assert values["e0"] == 2 * 5 * raw  # five members, tested at alpha / 2
    assert values["pass_rate"] == raw  # the primary test is not part of the family
    assert found.analysis and [m.p_value for m in found.analysis.metrics] == [raw] * 3


@pytest.mark.parametrize(
    ("width", "categories", "members"), [(1, 1, 1), (4, 1, 4), (1, 3, 4), (4, 3, 7)]
)
def test_every_added_hypothesis_widens_the_family(
    width: int, categories: int, members: int
) -> None:
    """All evaluators and category c0 fail the same 12 cases; other categories do not change."""
    old: Sequence[State] = [(True,) * width] * 60
    new: Sequence[State] = [(False,) * width] * 12 + [(True,) * width] * 48
    names = [f"c{0 if i < 12 else 1 + i % (categories - 1)}" for i in range(60)] if (
        categories > 1
    ) else ["c0"] * 60  # fmt: skip
    values = adjusted(judge(old, new, names))
    identical = width + (1 if categories > 1 else 0)  # hypotheses sharing the smallest p
    assert members == identical + max(categories - 1, 0)
    assert values["e0"] == pytest.approx(2 * members * mcnemar_exact(12, 0))
    assert values["pass_rate"] == mcnemar_exact(12, 0)


def test_the_family_can_withdraw_evaluator_confirmation() -> None:
    """Seven one-way failures: adjusted p = 0.031 alone, 0.094 in a family of three."""
    old: Sequence[State] = passes(20)
    new: Sequence[State] = fails(7) + passes(13)
    alone = judge(old, new)
    shared = judge(old, new, ["a"] * 10 + ["b"] * 10)
    assert [d.regressed for d in alone.deltas] == [True, True]
    assert [d.regressed for d in shared.deltas] == [True, False]
    assert alone.verdict is shared.verdict is Verdict.REGRESSION  # the pass rate still confirms
    # With six, even the lone evaluator is unconfirmed: 2 x 0.031 is above alpha.
    six = judge(old, fails(6) + passes(14))
    assert [d.regressed for d in six.deltas] == [True, False]


def test_evaluator_only_regression() -> None:
    old: Sequence[State] = [(True, False)] * 10 + [(True, True)] * 10
    new: Sequence[State] = [(False, False)] * 10 + [(True, True)] * 10
    found = judge(old, new)
    assert found.verdict is Verdict.REGRESSION
    assert [d.metric for d in found.deltas if d.regressed] == ["e0"]
