"""Measurement gates and run totals are reported only as far as the stored data supports."""

from datetime import UTC, datetime
from typing import Any

import pytest
from test_measurement_gates import ALL, calls, change, judge

from sentinelqa.domain.evaluation import Comparison, RunMetrics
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
)
from sentinelqa.reporting import measurements as module
from sentinelqa.reporting.explanation import build_explanation
from sentinelqa.reporting.json_report import build_report, render_json

GATE_NUMBERS = (
    "metric", "statistic", "limit", "outcome", "increase", "pairs", "required_pairs",
    "unusable_cases", "resamples", "seed", "detail",
)  # fmt: skip


def call(
    number: int = 0,
    *,
    latency: float = 5.0,
    cached: bool = False,
    failed: bool = False,
    tokens: int | None = 3,
    cost: float | None = 0.5,
    scoring_error: bool = False,
) -> CaseResult:
    error = None
    if failed:
        error = ProviderErrorInfo(kind=ProviderErrorKind.SERVER, message="SECRET-down")
    generation = GenerationResult(
        provider="mock",
        requested_model="m",
        latency_ms=latency,
        cached=cached,
        usage=None if tokens is None else TokenUsage(prompt_tokens=tokens, completion_tokens=0),
        estimated_cost_usd=cost,
        error=error,
    )
    scores: tuple[Score, ...] = ()
    if scoring_error:
        ref = EvaluatorRef(evaluator_id="e", version="1")
        scores = (Score(evaluator=ref, value=0.0, error="boom"),)
    return CaseResult(case_id=f"c{number:03}", generation=generation, scores=scores)


def stored(
    run_id: str = "r",
    *,
    latency: float | None = 5.0,
    tokens: int | None = 3,
    cost: float | None = 0.5,
    total: int = 1,
    policy: dict[str, Any] | None = None,
    metrics: bool = True,
) -> RunRecord:
    values = RunMetrics(
        total=total, passed=total, failed=0, errored=0, pass_rate=1.0, error_rate=0.0,
        evaluator_pass_rates={}, mean_latency_ms=latency, total_tokens=tokens,
        estimated_cost_usd=cost,
    )  # fmt: skip
    config = RunConfig(
        dataset_name="d", dataset_hash="h", prompt_name="p", prompt_hash="h",
        provider="mock", model="m", policy=policy or {},
    )  # fmt: skip
    return RunRecord(
        run_id=run_id,
        config=config,
        status=RunStatus.COMPLETED if metrics else RunStatus.FAILED,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        metrics=values.model_dump(mode="json") if metrics else None,
    )


def totals(run: RunRecord | None, results: list[CaseResult] | None) -> dict[str, Any]:
    """The candidate's run totals in a report without a comparison."""
    block = build_explanation(None, run=run, results=results)["measurements"]
    found: dict[str, Any] = block["run_totals"]["candidate"]
    return found


def block_of(found: Comparison | None, **kwargs: Any) -> dict[str, Any]:
    block: dict[str, Any] = build_explanation(found, **kwargs)["measurements"]
    return block


# --- gates -------------------------------------------------------------------------


def gated() -> Comparison:
    found: Comparison = judge(calls(), change(calls(), "latency", 1.5), max_relative_increase=ALL)
    return found


def test_evaluated_gates_repeat_what_the_engine_stored() -> None:
    found = gated()
    assert found.analysis
    block = block_of(found)
    assert (block["status"], block["reason"]) == ("evaluated", None)
    for gate, result in zip(block["gates"], found.analysis.measurements, strict=True):
        expected = result.model_dump(mode="json")
        assert [gate[key] for key in GATE_NUMBERS] == [expected[key] for key in GATE_NUMBERS]
        assert gate["status"] == "measured" and gate["quantity"] == "relative_increase"
        assert gate["interval"] == {
            **expected["interval"],
            "confidence": result.confidence,
            "method": "paired_percentile_bootstrap",
        }
        assert not {"baseline", "candidate", "p_value"} & set(gate)


def test_a_gate_that_could_not_measure_has_no_number() -> None:
    found = judge(calls(20), calls(20), max_relative_increase={"latency_ms": 0.1})
    block = block_of(found)
    (gate,) = block["gates"]
    assert (block["status"], gate["status"]) == ("no_applicable_results", "no_measurement")
    assert gate["outcome"] == "inconclusive"  # the engine's own result
    assert gate["increase"] is None and gate["interval"] is None


def test_an_early_stop_leaves_configured_gates_not_evaluated() -> None:
    found = judge(calls(5), calls(5), max_relative_increase={"cost_usd": 0.2}, min_cases=10)
    block = block_of(found)
    assert (block["status"], block["reason"]) == ("not_evaluated", "comparison_stopped")
    (gate,) = block["gates"]
    assert (gate["metric"], gate["limit"], gate["status"]) == ("cost_usd", 0.2, "not_evaluated")
    assert [gate[k] for k in ("outcome", "increase", "pairs", "detail", "statistic")] == [None] * 5


def test_gates_are_unknown_without_analysis() -> None:
    block = block_of(gated().model_copy(update={"analysis": None}))
    assert block["status"] == "unknown"
    assert [g["status"] for g in block["gates"]] == ["unknown"] * 3
    assert [g["outcome"] for g in block["gates"]] == [None] * 3


def test_no_configured_gate() -> None:
    block = block_of(judge(calls(), calls()))
    assert (block["status"], block["reason"], block["gates"]) == ("not_configured", None, [])


def test_without_a_comparison_the_run_s_own_policy_shows_what_is_configured() -> None:
    policy = {"min_cases": 10, "max_relative_increase": {"total_tokens": 0.3, "cost_usd": 0.2}}
    block = block_of(None, run=stored(policy=policy))
    assert (block["status"], block["reason"]) == ("not_evaluated", "not_compared")
    assert [(g["metric"], g["limit"], g["outcome"]) for g in block["gates"]] == [
        ("cost_usd", 0.2, None),
        ("total_tokens", 0.3, None),
    ]
    assert block_of(None, run=stored(policy={"min_cases": 10}))["status"] == "not_configured"
    for run in (None, stored()):  # no record, or a record without a stored policy
        unknown = block_of(None, run=run)
        assert (unknown["status"], unknown["gates"]) == ("unknown", None)


# --- latency totals ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("latency", "results", "expected"),
    [
        (None, [call()], (None, "unavailable", "not_stored")),
        (0.0, [call(latency=0.0)], (None, "not_measured", "not_measured")),
        (0.0, [call(cached=True)], (None, "not_measured", "not_measured")),
        (5.0, [call()], (5.0, "uncached_successful_calls", None)),
        (5.0, [call(cached=True)], (5.0, "unknown", "cache_hits_present")),
        (5.0, None, (5.0, "unknown", "results_not_supplied")),
        (5.0, [], (5.0, "unknown", "results_incomplete")),
    ],
)
def test_stored_latency_is_only_given_the_basis_it_can_support(
    latency: float | None, results: list[CaseResult] | None, expected: tuple[object, ...]
) -> None:
    block = totals(stored(latency=latency), results)["latency"]
    assert (block["mean_ms"], block["basis"], block["reason"]) == expected


def test_a_failed_call_marked_cached_is_not_a_successful_cache_hit() -> None:
    results = [call(0), call(1, cached=True, failed=True)]
    block = totals(stored(total=2), results)["latency"]
    assert block["basis"] == "uncached_successful_calls"


def test_a_run_without_metrics_or_record_has_no_totals() -> None:
    for run, reason in ((stored(metrics=False), "not_stored"), (None, "run_not_supplied")):
        found = totals(run, [call()])
        assert found["latency"] == {"mean_ms": None, "basis": "unavailable", "reason": reason}
        assert (found["tokens"]["total"], found["tokens"]["reason"]) == (None, reason)
        assert (found["cost"]["estimated_usd"], found["cost"]["reason"]) == (None, reason)


def test_results_cannot_explain_the_totals_of_a_run_that_was_not_supplied() -> None:
    results = [call(tokens=None, cost=None)]
    assert totals(None, results) == totals(None, None)


@pytest.mark.parametrize(
    ("old_cached", "new_cached", "comparable"),
    [(False, False, True), (True, False, False), (False, True, False), (True, True, False)],
)
def test_latency_is_comparable_only_when_both_runs_measured_it_the_same_way(
    old_cached: bool, new_cached: bool, comparable: bool
) -> None:
    block = block_of(
        judge(calls(), calls()),
        run=stored("new"),
        baseline=stored("old"),
        results=[call(cached=new_cached)],
        baseline_results=[call(cached=old_cached)],
    )
    assert block["run_totals"]["latency_comparable"] is comparable


def test_without_a_comparison_there_is_nothing_to_compare() -> None:
    block = block_of(None, run=stored(), results=[call()])["run_totals"]
    assert block["latency_comparable"] is False
    assert block["baseline"]["latency"]["reason"] == "not_compared"
    assert block["baseline"]["tokens"]["total"] is None


# --- token and cost totals ---------------------------------------------------------

BASIS = "successful_calls_including_cache_hits"


def test_complete_totals_keep_the_stored_values_including_cache_hits() -> None:
    results = [
        call(0),
        call(1, cached=True, cost=0.0),
        call(2, failed=True, tokens=None, cost=None),
    ]
    found = totals(stored(tokens=6, cost=0.5, total=3), results)
    assert found["tokens"] == {"total": 6, "basis": BASIS, "reason": None}
    assert found["cost"] == {"estimated_usd": 0.5, "basis": BASIS, "reason": None}


def test_one_unknown_successful_call_hides_only_its_own_total() -> None:
    results = [call(0), call(1, tokens=None)]
    found = totals(stored(tokens=3, cost=1.0, total=2), results)  # an inconsistent stored sum
    assert found["tokens"] == {"total": None, "basis": BASIS, "reason": "unknown_for_some_calls"}
    assert found["cost"]["estimated_usd"] == 1.0
    found = totals(stored(tokens=6, cost=None, total=2), [call(0), call(1, cost=None)])
    assert found["cost"]["reason"] == "unknown_for_some_calls"
    assert found["tokens"]["total"] == 6


def test_a_missing_total_never_becomes_zero() -> None:
    found = totals(stored(tokens=None, cost=None), [call(failed=True)])
    assert (found["tokens"]["total"], found["tokens"]["reason"]) == (None, "not_stored")
    assert (found["cost"]["estimated_usd"], found["cost"]["reason"]) == (None, "not_stored")
    kept = totals(stored(tokens=0, cost=0.0), None)  # a stored zero is a value
    assert (kept["tokens"]["total"], kept["cost"]["estimated_usd"]) == (0, 0.0)


# --- per case ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("result", "cached", "measured"),
    [
        (call(latency=5.0), False, 5.0),
        (call(latency=0.0), False, None),
        (call(latency=0.0, cached=True), True, None),
        (call(latency=5.0, cached=True), True, None),
        (call(latency=5.0, failed=True), False, None),
        (call(latency=5.0, scoring_error=True), False, 5.0),
    ],
    ids=["measured", "zero", "cache hit", "cached with time", "failed", "evaluator error"],
)
def test_each_case_says_whether_its_latency_was_measured(
    result: CaseResult, cached: bool, measured: float | None
) -> None:
    (case,) = build_report(stored(), [result])["cases"]
    assert (case["cached"], case["measured_latency_ms"]) == (cached, measured)
    assert case["latency_ms"] == result.generation.latency_ms  # unchanged


def test_a_missing_latency_is_not_measured() -> None:
    generation = GenerationResult(provider="mock", requested_model="m")  # latency left unset
    (case,) = build_report(stored(), [CaseResult(case_id="a", generation=generation)])["cases"]
    assert (case["latency_ms"], case["measured_latency_ms"]) == (0.0, None)


# --- privacy and determinism -------------------------------------------------------


def test_the_block_holds_no_content_and_repeats_exactly() -> None:
    old, new = calls(), calls()
    new[0] = {"error": True}
    found = judge(old, new, max_relative_increase=ALL, max_error_rate=0.5)
    block = block_of(found, run=stored("new"), results=[call(failed=True)])
    assert "SECRET" not in render_json(block) and "down" not in render_json(block)
    assert render_json(block) == render_json(
        block_of(found, run=stored("new"), results=[call(failed=True)])
    )


def test_the_measurement_builder_cannot_compute_statistics() -> None:
    source = open(module.__file__, encoding="utf-8").read()
    for forbidden in ("engine.", "numpy", "compare(", "sum("):
        assert forbidden not in source


# --- whether a kept total could be checked -----------------------------------------


def reasons(run: RunRecord, results: list[CaseResult] | None) -> tuple[object, ...]:
    """(tokens, reason, cost, reason) for the candidate."""
    found = totals(run, results)
    tokens, cost = found["tokens"], found["cost"]
    assert tokens["basis"] == cost["basis"] == BASIS
    return (tokens["total"], tokens["reason"], cost["estimated_usd"], cost["reason"])


@pytest.mark.parametrize(
    ("results", "reason"),
    [
        (None, "results_not_supplied"),
        ([], "results_incomplete"),
        ([call(0)], "results_incomplete"),
        ([call(0), call(1), call(2)], "results_incomplete"),
        ([call(0), call(1)], None),
    ],
    ids=["not supplied", "empty", "partial", "too many", "complete"],
)
def test_a_kept_total_says_whether_it_could_be_checked(
    results: list[CaseResult] | None, reason: str | None
) -> None:
    run = stored(tokens=6, cost=1.0, total=2)
    assert reasons(run, results) == (6, reason, 1.0, reason)


@pytest.mark.parametrize(
    ("second", "expected"),
    [
        (call(1, tokens=None), (None, "unknown_for_some_calls", 1.0, None)),
        (call(1, cost=None), (6, None, None, "unknown_for_some_calls")),
        (call(1, failed=True, tokens=None, cost=None), (6, None, 1.0, None)),
    ],
    ids=["unknown usage", "unknown cost", "failed call"],
)
def test_tokens_and_cost_are_checked_separately(
    second: CaseResult, expected: tuple[object, ...]
) -> None:
    assert reasons(stored(tokens=6, cost=1.0, total=2), [call(0), second]) == expected


def test_an_unknown_call_among_partial_results_still_hides_only_its_total() -> None:
    found = reasons(stored(tokens=6, cost=1.0, total=2), [call(0, tokens=None)])
    assert found == (None, "unknown_for_some_calls", 1.0, "results_incomplete")


@pytest.mark.parametrize("results", [None, [call(0)]])
def test_a_total_that_was_never_stored_stays_not_stored(results: list[CaseResult] | None) -> None:
    run = stored(tokens=None, cost=None, total=2)
    assert reasons(run, results) == (None, "not_stored", None, "not_stored")


def test_a_run_with_no_cases_is_complete_with_no_results() -> None:
    assert reasons(stored(tokens=0, cost=0.0, total=0), []) == (0, None, 0.0, None)
    empty = stored(tokens=None, cost=None, total=0)  # what the engine stores for no cases
    assert reasons(empty, []) == (None, "not_stored", None, "not_stored")
