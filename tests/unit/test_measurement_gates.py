"""Opt-in latency, token and cost gates."""

import math
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from sentinelqa.domain.evaluation import Baseline, Comparison, RegressionPolicy
from sentinelqa.domain.generation import (
    GenerationResult,
    ProviderErrorInfo,
    ProviderErrorKind,
    TokenUsage,
)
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
from sentinelqa.engine.statistics import bootstrap_median_ratio

Case = dict[str, object]


def calls(
    count: int = 40,
    latency: Callable[[int], float] = lambda i: 100 + i % 7,
    tokens: Callable[[int], int | None] = lambda i: 200 + i % 11,
    cost: Callable[[int], float | None] = lambda i: 0.001 * (1 + i % 5),
) -> list[Case]:
    return [{"latency": latency(i), "tokens": tokens(i), "cost": cost(i)} for i in range(count)]


def change(cases: list[Case], key: str, factor: float) -> list[Case]:
    scaled = [dict(c) for c in cases]
    for case in scaled:
        value = case[key]
        assert isinstance(value, int | float)
        case[key] = round(value * factor) if key == "tokens" else value * factor
    return scaled


def case_result(number: int, case: Case) -> CaseResult:
    case_id = f"c{number:03}"
    if case.get("error"):
        generation = GenerationResult(
            provider="mock",
            requested_model="m",
            error=ProviderErrorInfo(kind=ProviderErrorKind.SERVER, message="down"),
        )
        return CaseResult(case_id=case_id, generation=generation)
    tokens = case.get("tokens")
    generation = GenerationResult.model_validate(
        {
            "provider": "mock",
            "requested_model": "m",
            "latency_ms": case["latency"],
            "usage": None
            if tokens is None
            else TokenUsage.model_validate({"prompt_tokens": tokens, "completion_tokens": 0}),
            "estimated_cost_usd": case["cost"],
            "cached": case.get("cached", False),
        }
    )
    passed = bool(case.get("passed", True))
    score = Score(
        evaluator=EvaluatorRef(evaluator_id="e", version="1"),
        value=float(passed),
        passed=passed,
    )
    return CaseResult(case_id=case_id, generation=generation, scores=(score,))


def judge(old: Sequence[Case], new: Sequence[Case], **policy: object) -> Comparison:
    runs, results = [], []
    for name, cases in (("old", old), ("new", new)):
        rows = [case_result(i, c) for i, c in enumerate(cases)]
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
                metrics=compute_metrics(rows, ["e"]).model_dump(mode="json"),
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


ALL = {"latency_ms": 0.1, "total_tokens": 0.1, "cost_usd": 0.1}


def gate(found: Comparison, metric: str) -> str:
    assert found.analysis
    return next(m.outcome for m in found.analysis.measurements if m.metric == metric)


def test_no_gate_unless_configured() -> None:
    found = judge(calls(), change(calls(), "latency", 5))
    assert found.verdict is Verdict.PASS
    assert found.analysis and found.analysis.measurements == ()
    assert "measurements" not in found.model_dump(mode="json")["analysis"]


@pytest.mark.parametrize(
    ("key", "metric"),
    [("latency", "latency_ms"), ("tokens", "total_tokens"), ("cost", "cost_usd")],
)
def test_each_gate_detects_a_regression(key: str, metric: str) -> None:
    found = judge(calls(), change(calls(), key, 1.5), max_relative_increase=ALL)
    assert found.verdict is Verdict.REGRESSION
    assert gate(found, metric) == "regression"
    assert sum(m.outcome == "regression" for m in found.analysis.measurements) == 1  # type: ignore[union-attr]


def test_within_the_limit_passes_including_exactly_at_it() -> None:
    for factor in (1.0, 1.05, 1.1):
        found = judge(calls(), change(calls(), "latency", factor), max_relative_increase=ALL)
        assert found.verdict is Verdict.PASS, factor


def test_an_unestablished_increase_is_inconclusive() -> None:
    old = calls(latency=lambda i: 100.0)
    new = calls(latency=lambda i: 300.0 if i % 2 else 60.0)
    found = judge(old, new, max_relative_increase={"latency_ms": 0.1})
    assert found.verdict is Verdict.INCONCLUSIVE
    assert found.inconclusive_causes == ("measurement",)


def test_faster_and_cheaper_is_never_an_improvement() -> None:
    new = change(change(calls(), "latency", 0.2), "cost", 0.2)
    found = judge(calls(), new, max_relative_increase=ALL)
    assert found.verdict is Verdict.PASS


def test_gates_do_not_bypass_quality_safeguards() -> None:
    worse = [c | {"passed": i >= 10} for i, c in enumerate(change(calls(), "latency", 0.5))]
    assert judge(calls(), worse, max_relative_increase=ALL).verdict is Verdict.REGRESSION

    before = [c | {"passed": i >= 12} for i, c in enumerate(calls())]
    after = change(calls(), "latency", 3)
    found = judge(before, after, max_relative_increase={"latency_ms": 0.1})
    assert found.verdict is Verdict.REGRESSION  # not an improvement despite better quality


def test_the_median_does_not_see_rare_spikes() -> None:
    """Documented limitation: this is not a tail-latency guarantee."""
    old = calls(100, latency=lambda i: 100.0)
    new = calls(100, latency=lambda i: 1000.0 if i < 3 else 100.0)
    found = judge(old, new, max_relative_increase={"latency_ms": 0.1})
    assert found.verdict is Verdict.PASS


@pytest.mark.parametrize(
    ("damage", "metrics", "reason"),
    [
        ({"error": True}, ["latency_ms", "total_tokens", "cost_usd"], "errored: 1"),
        ({"cached": True}, ["latency_ms", "cost_usd"], "cached: 1"),
        ({"cost": None}, ["cost_usd"], "unknown: 1"),
        ({"tokens": None}, ["total_tokens"], "unknown: 1"),
    ],
)
def test_an_unusable_measurement_never_passes(
    damage: Case, metrics: list[str], reason: str
) -> None:
    new = calls()
    new[3] = new[3] | damage
    found = judge(calls(), new, max_relative_increase=ALL, max_error_rate=0.5)
    assert found.verdict is Verdict.INCONCLUSIVE
    assert found.analysis
    for result in found.analysis.measurements:
        if result.metric in metrics:
            assert result.outcome == "inconclusive" and reason in result.detail
            assert result.unusable_cases == 1 and result.increase is None
        else:
            assert result.outcome == "pass"  # cached token counts stay usable


@pytest.mark.parametrize(
    ("old", "new", "metric"),
    [
        (calls(cost=lambda i: 0.0), calls(), "cost_usd"),
        (calls(tokens=lambda i: 0), calls(), "total_tokens"),
        (calls(), calls(latency=lambda i: 0.0), "latency_ms"),
    ],
)
def test_zero_values_that_leave_no_ratio(old: list[Case], new: list[Case], metric: str) -> None:
    found = judge(old, new, max_relative_increase={metric: 0.1})
    assert found.verdict is Verdict.INCONCLUSIVE
    assert "no ratio to measure" in found.reasons[0]


def test_zero_candidate_cost_is_a_real_saving() -> None:
    found = judge(calls(), calls(cost=lambda i: 0.0), max_relative_increase={"cost_usd": 0.0})
    assert found.verdict is Verdict.PASS


@pytest.mark.parametrize(("count", "verdict"), [(29, Verdict.INCONCLUSIVE), (30, Verdict.PASS)])
def test_at_least_thirty_pairs(count: int, verdict: Verdict) -> None:
    found = judge(calls(count), calls(count), max_relative_increase={"latency_ms": 0.1})
    assert found.verdict is verdict


def test_min_cases_can_raise_the_minimum() -> None:
    found = judge(calls(40), calls(40), max_relative_increase=ALL, min_cases=40)
    assert found.analysis and {m.required_pairs for m in found.analysis.measurements} == {40}


@pytest.mark.parametrize("gates", [1, 2, 3])
def test_bonferroni_across_configured_gates(gates: int) -> None:
    limits = dict(list(ALL.items())[:gates])
    found = judge(calls(), calls(), max_relative_increase=limits)
    assert found.analysis
    for result in found.analysis.measurements:
        assert result.confidence == pytest.approx(1 - 0.05 / gates)
        assert result.resamples == 10_000


def test_strict_levels_use_more_resamples() -> None:
    found = judge(calls(), calls(), max_relative_increase=ALL, significance_level=0.001)
    assert found.analysis
    assert {m.resamples for m in found.analysis.measurements} == {150_000}


def test_results_are_repeatable() -> None:
    new = change(calls(latency=lambda i: 90 + i % 23), "tokens", 1.02)
    first = judge(calls(), new, max_relative_increase=ALL)
    second = judge(calls(), new, max_relative_increase=ALL)
    assert first.analysis == second.analysis and first.reasons == second.reasons


@pytest.mark.parametrize(
    "limits",
    [{"speed": 0.1}, {"latency_ms": -0.1}, {"latency_ms": "0.1"}, {"latency_ms": True},
     {"latency_ms": math.inf}],
)  # fmt: skip
def test_invalid_gate_configuration(limits: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        RegressionPolicy.model_validate({"max_relative_increase": limits})


@pytest.mark.parametrize(
    ("old", "new"), [([1.0], [1.0]), ([1.0, 2.0], [1.0]), ([1.0, 0.0], [1.0, 1.0])]
)
def test_median_ratio_rejects_unusable_samples(old: list[float], new: list[float]) -> None:
    with pytest.raises(ValueError):
        bootstrap_median_ratio(old, new)


def test_median_ratio_of_a_constant_factor() -> None:
    increase, interval = bootstrap_median_ratio([1.0, 2.0, 3.0, 4.0], [2.0, 4.0, 6.0, 8.0])
    assert (increase, interval.low, interval.high) == (1.0, 1.0, 1.0)


def test_a_wide_interval_within_the_limit_warns() -> None:
    old = calls(latency=lambda i: 100.0)
    new = calls(latency=lambda i: 140.0 if i % 5 in (0, 1) else 100.0)  # 40% slower: typical not
    found = judge(old, new, max_relative_increase={"latency_ms": 0.1})
    assert found.verdict is Verdict.PASS
    assert any("not ruled out" in r for r in found.reasons if r.startswith("warning:"))
