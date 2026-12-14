"""The report's explanation repeats the engine's verdict and evidence; it decides nothing."""

import json
import math
from datetime import UTC, datetime
from typing import Any

import pytest
from test_measurement_gates import calls, change
from test_measurement_gates import judge as judge_calls
from test_regression_detector import State, errors, fails, judge, passes

from sentinelqa.cli import gate_output
from sentinelqa.domain.datasets import DatasetVersion, TestCase
from sentinelqa.domain.evaluation import Classification, Comparison, RegressionPolicy
from sentinelqa.domain.generation import GenerationResult, ProviderErrorInfo, ProviderErrorKind
from sentinelqa.domain.runs import (
    CaseResult,
    CaseStatus,
    EvaluatorRef,
    RunConfig,
    RunRecord,
    RunStatus,
    Score,
    Verdict,
)
from sentinelqa.engine.drift_detector import summarize_drift
from sentinelqa.engine.regression_detector import category_thresholds, unevaluated_limit
from sentinelqa.reporting import explanation as module
from sentinelqa.reporting.explanation import CAUSE_LABELS, build_explanation
from sentinelqa.reporting.json_report import render_json

STATS = ("pairs", "p_value", "adjusted_p_value", "worst_case_difference")


def two_evaluators() -> Comparison:
    old: list[State] = [(True, True)] * 40
    new: list[State] = [(True, False)] * 9 + [(True, True)] * 31
    found: Comparison = judge(old, new, ["a"] * 20 + ["b"] * 20)
    return found


# One comparison for every verdict and classification the engine can produce. An invalid
# comparison needs runs with different configurations and is covered in the integration tests.
SCENARIOS: dict[str, tuple[Any, Verdict, Classification]] = {
    "pass": (
        lambda: judge(passes(100), passes(100)),
        Verdict.PASS,
        Classification.NO_MEANINGFUL_CHANGE,
    ),
    "regression": (
        lambda: judge(passes(40), fails(12) + passes(28)),
        Verdict.REGRESSION,
        Classification.REGRESSION,
    ),
    "improvement": (
        lambda: judge(fails(30) + passes(70), passes(100)),
        Verdict.IMPROVEMENT,
        Classification.SIGNIFICANT_IMPROVEMENT,
    ),
    "not significant": (
        lambda: judge(passes(20), fails(2) + passes(18)),
        Verdict.INCONCLUSIVE,
        Classification.INCONCLUSIVE,
    ),
    "too few cases": (
        lambda: judge(passes(5), passes(5)),
        Verdict.INCONCLUSIVE,
        Classification.INSUFFICIENT_DATA,
    ),
    "too many errors": (
        lambda: judge(passes(20), errors(5) + passes(15)),
        Verdict.INCONCLUSIVE,
        Classification.INSUFFICIENT_DATA,
    ),
}


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_every_verdict_is_explained_as_the_engine_decided_it(name: str) -> None:
    make, verdict, classification = SCENARIOS[name]
    found: Comparison = make()
    assert found.verdict is verdict and found.analysis
    section = build_explanation(found)
    assert section["compared"] is True
    assert section["verdict"] == verdict.value
    assert section["classification"] == classification.value
    assert [r["text"] for r in section["reasons"]] == list(found.reasons)
    assert [r["is_warning"] for r in section["reasons"]] == [
        r.startswith("warning: ") for r in found.reasons
    ]
    assert [c["code"] for c in section["causes"]] == list(found.inconclusive_causes)
    assert all(c["label"] != c["code"] for c in section["causes"])


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_every_number_is_the_engine_s_own(name: str) -> None:
    found: Comparison = SCENARIOS[name][0]()
    section = build_explanation(found)
    assert found.analysis
    tests = {t.metric: t for t in found.analysis.metrics}
    assert [m["name"] for m in section["metrics"]] == [d.metric for d in found.deltas]
    assert section["metrics_evaluated"] is bool(found.deltas)
    for item, delta in zip(section["metrics"], found.deltas, strict=True):
        test = tests[delta.metric]
        assert [item[key] for key in STATS] == [getattr(test, key) for key in STATS]
        assert (item["baseline_rate"], item["candidate_rate"]) == (delta.baseline, delta.candidate)
        assert (item["difference"], item["allowed_drop"]) == (delta.delta, delta.allowed_drop)
        assert item["confirmed_regression"] is delta.regressed
        assert item["interval"] == {
            "low": test.interval.low,
            "high": test.interval.high,
            "confidence": 1 - found.analysis.significance_level,
            "method": "newcombe",
        }


def test_raw_and_adjusted_p_values_stay_apart() -> None:
    overall, first, second = build_explanation(two_evaluators())["metrics"]
    assert (overall["kind"], first["kind"], second["kind"]) == ("overall", "evaluator", "evaluator")
    assert overall["adjusted_p_value"] == overall["p_value"]  # the pass rate is not adjusted
    assert second["adjusted_p_value"] > second["p_value"]


def test_an_observed_drop_is_not_called_a_regression_without_evidence() -> None:
    found = judge(passes(20), fails(2) + passes(18))
    overall = build_explanation(found)["metrics"][0]
    assert overall["observed_decline"] is True and overall["confirmed_regression"] is False
    unchanged = build_explanation(judge(passes(100), passes(100)))["metrics"][0]
    assert unchanged["observed_decline"] is False


def test_a_gate_regression_marks_no_quality_metric_as_regressed() -> None:
    found = judge_calls(
        calls(), change(calls(), "latency", 2), max_relative_increase={"latency_ms": 0.1}
    )
    section = build_explanation(found)
    assert section["verdict"] == "regression"
    assert not any(m["confirmed_regression"] or m["observed_decline"] for m in section["metrics"])


def test_thresholds_are_the_effective_ones() -> None:
    policy = {"significance_level": 0.01, "max_pass_rate_drop": 0.2, "category_max_drop": 0.3}
    found = judge(passes(100), passes(100), ["a", "b"] * 50, **policy)
    thresholds = build_explanation(found)["thresholds"]
    settings, derived = thresholds["policy"], thresholds["derived"]
    assert set(settings) == set(RegressionPolicy.model_fields)  # including unsaved defaults
    assert settings["significance_level"] == {"value": 0.01, "equals_default": False}
    assert settings["min_cases"] == {"value": 10, "equals_default": True}
    assert settings["max_newly_failing_rate"] == {"value": None, "equals_default": True}
    assert settings["max_relative_increase"] == {"value": {}, "equals_default": True}
    assert derived["interval_confidence"] == 0.99 and derived["raw_evidence_level"] == 0.05
    assert (derived["category_confirmed_drop"], derived["category_unconfirmed_drop"]) == (
        category_thresholds(found.policy)
    )
    assert derived["category_rules_applied"] is True
    for item in build_explanation(found)["metrics"]:
        assert item["unevaluated_limit"] == unevaluated_limit(found.policy, item["allowed_drop"])


def test_a_single_category_applies_no_category_rule() -> None:
    section = build_explanation(judge(passes(100), passes(100)))
    assert section["thresholds"]["derived"]["category_rules_applied"] is False


def test_the_level_is_reported_when_it_is_the_default() -> None:
    found = judge(passes(100), passes(100))
    assert "significance_level" not in found.policy.model_dump(mode="json")
    level = build_explanation(found)["thresholds"]["policy"]["significance_level"]
    assert level == {"value": 0.05, "equals_default": True}


def test_a_comparison_that_stopped_early_has_no_invented_evidence() -> None:
    section = build_explanation(judge(passes(5), passes(5)))
    assert section["metrics"] == [] and section["metrics_evaluated"] is False
    assert section["thresholds"]["derived"]["category_rules_applied"] is None


def test_a_record_without_analysis_leaves_the_unknown_null() -> None:
    old = judge(passes(40), fails(12) + passes(28)).model_copy(update={"analysis": None})
    section = build_explanation(old)
    assert section["classification"] is None
    assert section["metrics_evaluated"] is False
    assert [m["name"] for m in section["metrics"]] == [d.metric for d in old.deltas] != []
    for item in section["metrics"]:
        assert [item[key] for key in (*STATS, "interval")] == [None] * 5
        assert item["confirmed_regression"] is True  # the stored flag is still the engine's


def test_deltas_without_tests_are_shown_but_not_called_evaluated() -> None:
    found = judge(passes(40), fails(12) + passes(28))
    assert found.analysis and found.analysis.metrics and found.deltas
    untested = found.analysis.model_copy(update={"metrics": ()})
    section = build_explanation(found.model_copy(update={"analysis": untested}))
    assert section["metrics_evaluated"] is False
    assert section["classification"] == "regression"  # the rest of the analysis still counts
    for item, delta in zip(section["metrics"], found.deltas, strict=True):
        assert (item["name"], item["difference"]) == (delta.metric, delta.delta)
        assert [item[key] for key in (*STATS, "interval")] == [None] * 5
    assert build_explanation(found)["metrics_evaluated"] is True


def test_a_run_that_was_not_compared_has_no_verdict() -> None:
    section = build_explanation(None)
    assert section["compared"] is False and section["verdict"] is None
    assert section["metrics"] == [] and section["thresholds"] is None


def test_the_output_is_strict_deterministic_json() -> None:
    first = render_json({"explanation": build_explanation(two_evaluators())})
    second = render_json({"explanation": build_explanation(two_evaluators())})
    assert first == second

    def reject(value: str) -> None:
        raise AssertionError(f"not JSON: {value}")

    json.loads(first, parse_constant=reject)


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_non_finite_numbers_are_refused(value: float) -> None:
    with pytest.raises(ValueError):
        render_json({"value": value})


def test_cause_labels_match_the_command_line() -> None:
    for code, label in gate_output._CAUSES.items():
        assert CAUSE_LABELS[code] == label


def test_an_unknown_cause_is_shown_as_it_is() -> None:
    odd = judge(passes(5), passes(5)).model_copy(update={"inconclusive_causes": ("new_cause",)})
    assert build_explanation(odd)["causes"] == [{"code": "new_cause", "label": "new_cause"}]


def test_the_builder_cannot_compute_statistics() -> None:
    source = open(module.__file__, encoding="utf-8").read()
    for forbidden in ("engine.statistics", "engine.pairing", "scipy", "compare("):
        assert forbidden not in source


# --- categories -------------------------------------------------------------------

HALVES = ["a"] * 50 + ["b"] * 50
CATEGORY_FIELDS = (
    "pairs", "excluded", "baseline_rate", "candidate_rate", "difference", "p_value",
    "adjusted_p_value",
)  # fmt: skip


def test_category_rows_carry_the_engine_s_numbers_in_its_order() -> None:
    old = passes(50) + fails(10) + passes(40)
    new = fails(5) + passes(95)  # one category falls, the other rises
    found = judge(old, new, HALVES)
    assert found.analysis
    block = build_explanation(found)["categories"]
    assert (block["status"], block["reason"]) == ("evaluated", None)
    assert [c["name"] for c in block["items"]] == ["a", "b"]
    for item, result in zip(block["items"], found.analysis.categories, strict=True):
        assert [item[key] for key in CATEGORY_FIELDS] == [
            getattr(result, key) for key in CATEGORY_FIELDS
        ]
        assert item["status"] == "paired"
    fell, rose = block["items"]
    assert fell["difference"] < 0 and fell["observed_decline"] is True
    assert rose["difference"] > 0 and rose["observed_decline"] is False
    assert fell["adjusted_p_value"] > fell["p_value"]


@pytest.mark.parametrize(
    ("old", "new", "verdict"),
    [
        (passes(100), passes(100), Verdict.PASS),
        (passes(100), fails(20) + passes(80), Verdict.REGRESSION),
        (fails(30) + passes(70), passes(100), Verdict.IMPROVEMENT),
        (passes(100), fails(2) + passes(98), Verdict.PASS),
    ],
)
def test_no_category_is_ever_called_confirmed(
    old: list[State], new: list[State], verdict: Verdict
) -> None:
    found = judge(old, new, HALVES)
    assert found.verdict is verdict
    items = build_explanation(found)["categories"]["items"]
    assert [item["confirmed_regression"] for item in items] == [None, None]


def test_a_category_that_makes_the_verdict_inconclusive_is_not_called_confirmed() -> None:
    found = judge(passes(100), fails(2) + passes(98), ["a"] * 10 + ["b"] * 90)
    assert found.verdict is Verdict.INCONCLUSIVE
    small = build_explanation(found)["categories"]["items"][0]
    assert small["observed_decline"] is True and small["confirmed_regression"] is None


def test_one_category_has_rates_but_no_applicable_rule() -> None:
    block = build_explanation(judge(passes(100), fails(2) + passes(98)))["categories"]
    assert (block["status"], block["reason"]) == ("no_applicable_results", "single_category")
    (item,) = block["items"]
    assert item["difference"] == -0.02 and item["adjusted_p_value"] is None
    assert item["confirmed_regression"] is None


def test_a_category_with_no_paired_cases_has_no_figures() -> None:
    found = judge(passes(100), errors(4) + passes(96), ["a"] * 4 + ["b"] * 96,
                  max_error_rate=0.05)  # fmt: skip
    empty = build_explanation(found)["categories"]["items"][0]
    assert (empty["status"], empty["pairs"], empty["excluded"]) == ("no_paired_cases", 0, 4)
    assert [empty[key] for key in CATEGORY_FIELDS[2:]] == [None] * 5
    assert empty["observed_decline"] is None


def test_an_early_stop_lists_no_categories() -> None:
    found = judge(passes(5), passes(5), ["a", "a", "b", "b", "b"])
    block = build_explanation(found)["categories"]
    assert block == {"status": "not_evaluated", "reason": "comparison_stopped", "items": []}


def test_categories_are_unknown_without_analysis_and_absent_without_a_comparison() -> None:
    old = judge(passes(100), passes(100), HALVES).model_copy(update={"analysis": None})
    assert build_explanation(old)["categories"] == {
        "status": "unknown", "reason": None, "items": []
    }  # fmt: skip
    assert build_explanation(None)["categories"] == {
        "status": "not_evaluated", "reason": "not_compared", "items": []
    }  # fmt: skip


# --- drift -------------------------------------------------------------------------

NOTHING = {"added": None, "removed": None, "changed": None, "category_counts": None}


def record(run_id: str, dataset_hash: str) -> RunRecord:
    config = RunConfig(
        dataset_name="d",
        dataset_hash=dataset_hash,
        prompt_name="p",
        prompt_hash="h",
        provider="mock",
        model="m",
    )
    created = datetime(2026, 1, 1, tzinfo=UTC)
    return RunRecord(run_id=run_id, config=config, status=RunStatus.COMPLETED, created_at=created)


def cases(*specs: tuple[str, str, str]) -> DatasetVersion:
    return DatasetVersion(
        name="d",
        cases=tuple(
            TestCase(case_id=i, inputs={"n": 1}, category=category, expected=expected)
            for i, category, expected in specs
        ),
    )


def drift_of(found: Comparison, old_hash: str | None, new_hash: str | None) -> dict[str, Any]:
    """`None` leaves that run record out. The compared runs are called "old" and "new"."""
    section = build_explanation(
        found,
        run=None if new_hash is None else record("new", new_hash),
        baseline=None if old_hash is None else record("old", old_hash),
    )
    drift: dict[str, Any] = section["drift"]
    return drift


def test_equal_hashes_of_the_compared_runs_show_an_unchanged_dataset() -> None:
    found = judge(passes(20), passes(20))
    assert found.analysis and found.analysis.drift is None
    assert drift_of(found, "same", "same") == {"status": "unchanged", **NOTHING}


@pytest.mark.parametrize(
    ("old_hash", "new_hash"), [("x", "y"), (None, "y"), ("x", None), (None, None)]
)
def test_no_summary_is_unknown_unless_the_hashes_match(
    old_hash: str | None, new_hash: str | None
) -> None:
    found = judge(passes(20), passes(20))
    assert drift_of(found, old_hash, new_hash) == {"status": "unknown", **NOTHING}


@pytest.mark.parametrize(
    ("old_hash", "new_hash"), [("", ""), ("same", ""), ("", "same")],
    ids=["both", "candidate", "baseline"],
)  # fmt: skip
def test_an_empty_hash_never_shows_an_unchanged_dataset(old_hash: str, new_hash: str) -> None:
    found = judge(passes(20), passes(20))
    assert drift_of(found, old_hash, new_hash) == {"status": "unknown", **NOTHING}
    bare = found.model_copy(update={"analysis": None})
    assert drift_of(bare, old_hash, new_hash) == {"status": "unknown", **NOTHING}


def test_a_drift_summary_outranks_the_hashes() -> None:
    summary = summarize_drift(cases(("gone", "a", "x")), cases(("new", "b", "x")))
    assert summary
    found = judge(passes(20), passes(20))
    assert found.analysis
    analysis = found.analysis.model_copy(update={"drift": summary})
    summarised = found.model_copy(update={"analysis": analysis})
    for old_hash, new_hash in (("", ""), ("same", "same"), (None, None)):
        drift = drift_of(summarised, old_hash, new_hash)
        assert drift["status"] == "changed"
        assert (drift["added"], drift["removed"], drift["changed"]) == (["new"], ["gone"], [])
        assert drift["category_counts"] == {"baseline": {"a": 1}, "candidate": {"b": 1}}


def test_records_of_other_runs_prove_nothing() -> None:
    found = judge(passes(20), passes(20))
    section = build_explanation(found, run=record("other", "same"), baseline=record("old", "same"))
    assert section["drift"] == {"status": "unknown", **NOTHING}


def test_the_engine_s_drift_summary_is_listed() -> None:
    before = cases(("keep", "a", "x"), ("gone", "a", "x"), ("edit", "b", "x"))
    after = cases(("keep", "a", "x"), ("edit", "b", "y"), ("new2", "c", "x"), ("new1", "c", "x"))
    found = judge(passes(20), passes(20))
    assert found.analysis
    analysis = found.analysis.model_copy(update={"drift": summarize_drift(before, after)})
    drift = drift_of(found.model_copy(update={"analysis": analysis}), "x", "y")
    assert drift == {
        "status": "changed",
        "added": ["new1", "new2"],
        "removed": ["gone"],
        "changed": ["edit"],
        "category_counts": {"baseline": {"a": 2, "b": 1}, "candidate": {"a": 1, "b": 1, "c": 2}},
    }


def test_drift_without_a_comparison_or_analysis() -> None:
    assert drift_of_nothing() == {"status": "not_compared", **NOTHING}
    old = judge(passes(20), passes(20)).model_copy(update={"analysis": None})
    assert drift_of(old, "x", "y") == {"status": "unknown", **NOTHING}
    assert drift_of(old, "same", "same") == {"status": "unchanged", **NOTHING}


def drift_of_nothing() -> dict[str, Any]:
    drift: dict[str, Any] = build_explanation(None)["drift"]
    return drift


def test_the_new_blocks_only_add_to_the_section() -> None:
    assert list(build_explanation(None)) == list(build_explanation(two_evaluators()))
    assert list(build_explanation(None))[-6:] == [
        "metrics", "categories", "drift", "exclusions", "errors", "measurements"
    ]  # fmt: skip


# --- exclusions --------------------------------------------------------------------

UNKNOWN_COUNTS = {"paired": None, "total": None, "previously_passing_now_excluded": None,
                  "items": None}  # fmt: skip


def exclusions(found: Comparison | None) -> dict[str, Any]:
    block: dict[str, Any] = build_explanation(found)["exclusions"]
    return block


def mixed_states() -> Comparison:
    """Cases 0-3 cannot be paired, in four different ways; 16 can."""
    old: list[State] = ["P", "P", "E", "E"] + passes(16)
    new: list[State | None] = ["E", None, "P", "E"] + passes(16)
    found: Comparison = judge(old, new, max_error_rate=1.0)
    return found


def test_excluded_cases_are_listed_as_the_engine_recorded_them() -> None:
    found = judge(passes(20), errors(2) + passes(18), max_error_rate=0.5)
    assert found.analysis
    block = exclusions(found)
    assert (block["status"], block["reason"]) == ("evaluated", None)
    assert (block["paired"], block["total"]) == (18, 2)
    assert block["previously_passing_now_excluded"] == 2
    assert block["items"] == [e.model_dump(mode="json") for e in found.analysis.excluded]
    assert block["items"][0] == {
        "case_id": "c000", "category": "x", "baseline": "passed", "candidate": "errored"
    }  # fmt: skip


def test_no_exclusions_is_a_real_zero() -> None:
    block = exclusions(judge(passes(20), passes(20)))
    assert block == {
        "status": "evaluated", "reason": None, "paired": 20, "total": 0,
        "previously_passing_now_excluded": 0, "items": [],
    }  # fmt: skip


@pytest.mark.parametrize(
    ("before", "after", "states", "counted"),
    [
        ("P", "E", ("passed", "errored"), 1),
        ("P", None, ("passed", "missing"), 1),
        ("E", "P", ("errored", "passed"), 0),
        ("E", "E", ("errored", "errored"), 0),
        ("E", None, ("errored", "missing"), 0),
        ("F", "E", ("failed", "errored"), 0),
        (None, "P", ("missing", "passed"), 0),
    ],
)
def test_only_a_previous_pass_that_is_now_gone_is_counted(
    before: str | None, after: str | None, states: tuple[str, str], counted: int
) -> None:
    old: list[State | None] = [before] + passes(19)
    new: list[State | None] = [after] + passes(19)
    block = exclusions(judge(old, new, max_error_rate=1.0))
    (item,) = block["items"]
    assert (item["baseline"], item["candidate"]) == states
    assert (block["total"], block["previously_passing_now_excluded"]) == (1, counted)


def test_counts_and_engine_order_are_kept() -> None:
    found = mixed_states()
    assert found.analysis
    block = exclusions(found)
    assert (block["paired"], block["total"]) == (found.analysis.paired_cases, 4) == (16, 4)
    assert block["previously_passing_now_excluded"] == 2
    assert [i["case_id"] for i in block["items"]] == [e.case_id for e in found.analysis.excluded]
    flipped = found.analysis.model_copy(update={"excluded": found.analysis.excluded[::-1]})
    reordered = exclusions(found.model_copy(update={"analysis": flipped}))
    assert reordered["items"] == block["items"][::-1]  # not sorted by the report


def test_an_early_stop_keeps_the_exclusions_it_found() -> None:
    found = judge(passes(20), errors(5) + passes(15))  # too many errors
    assert found.analysis and found.analysis.categories == ()
    block = exclusions(found)
    assert (block["status"], block["paired"], block["total"]) == ("evaluated", 15, 5)


def test_cases_that_were_never_paired_have_no_counts() -> None:
    found = judge(passes(20), passes(20))
    assert found.analysis
    unpaired = found.analysis.model_copy(
        update={
            "paired_cases": 0,
            "excluded": (),
            "classification": Classification.INVALID_COMPARISON,
        }
    )
    block = exclusions(found.model_copy(update={"analysis": unpaired}))
    assert block == {"status": "not_evaluated", "reason": "invalid_comparison", **UNKNOWN_COUNTS}
    assert exclusions(None) == {
        "status": "not_evaluated", "reason": "not_compared", **UNKNOWN_COUNTS
    }  # fmt: skip


def test_exclusions_are_unknown_without_analysis() -> None:
    old = mixed_states().model_copy(update={"analysis": None})
    assert exclusions(old) == {"status": "unknown", "reason": None, **UNKNOWN_COUNTS}


def test_exclusions_leave_the_other_blocks_alone_and_repeat_exactly() -> None:
    found = judge(passes(20), errors(2) + passes(18), max_error_rate=0.5)
    section = build_explanation(found)
    assert section["categories"]["status"] == "no_applicable_results"
    assert section["drift"]["status"] == "unknown"
    assert section["metrics_evaluated"] is True
    assert render_json(build_explanation(mixed_states())) == render_json(
        build_explanation(mixed_states())
    )


# --- errors ------------------------------------------------------------------------

NOT_COUNTED = {"recorded_cases": None, "errored_cases": None, "by_cause": None,
               "evaluator_failures": None}  # fmt: skip
NOTHING_FAILED: dict[str, Any] = {"errored_cases": 0, "by_cause": [], "evaluator_failures": []}
CATEGORIES = [f"provider:{kind.value}" for kind in ProviderErrorKind] + [
    "prompt_render",
    "evaluator",
]


def recorded(
    case_id: str,
    category: str | None = None,
    *,
    broken: str | None = None,
    failing: tuple[str, ...] = (),
    passing: tuple[str, ...] = (),
) -> CaseResult:
    """One stored result. `broken` is the message of a generation error."""
    error = None
    if broken is not None:
        error = ProviderErrorInfo(kind=ProviderErrorKind.INVALID_REQUEST, message=broken)
    scores = [
        Score(
            evaluator=EvaluatorRef(evaluator_id=name, version="1"),
            value=0.0,
            reason="boom" if name in failing else "",
            error="boom" if name in failing else None,
        )
        for name in (*failing, *passing)
    ]
    return CaseResult(
        case_id=case_id,
        generation=GenerationResult(provider="mock", requested_model="m", error=error),
        scores=tuple(scores),
        error_category=category,
    )


def side(results: list[CaseResult] | None, run: RunRecord | None = None) -> dict[str, Any]:
    """The candidate side of the errors block for a run that was not compared."""
    block: dict[str, Any] = build_explanation(None, run=run, results=results)["errors"]
    found: dict[str, Any] = block["candidate"]
    return found


def test_every_recorded_category_is_a_cause_of_its_own() -> None:
    assert len(CATEGORIES) == 11
    results = [recorded(f"c{i:02}", name, broken="x") for i, name in enumerate(CATEGORIES)]
    block = side(results)
    assert (block["recorded_cases"], block["errored_cases"]) == (11, 11)
    assert block["by_cause"] == sorted(
        (
            {"cause": name, "total": 1, "case_ids": [f"c{i:02}"]}
            for i, name in enumerate(CATEGORIES)
        ),
        key=lambda entry: str(entry["cause"]),
    )


def test_an_errored_case_without_a_category_is_unspecified() -> None:
    results = [recorded("a", broken="provider timeout"), recorded("b", failing=("exact",))]
    block = side(results)
    assert block["errored_cases"] == 2
    # The error kind and message are not used to guess a cause.
    assert block["by_cause"] == [{"cause": "unspecified", "total": 2, "case_ids": ["a", "b"]}]


@pytest.mark.parametrize("category", ["prompt_render", "provider:unknown"])
def test_the_cause_is_the_category_not_the_error_kind_or_message(category: str) -> None:
    block = side([recorded("a", category, broken="invalid_request: rate_limit timeout")])
    assert [entry["cause"] for entry in block["by_cause"]] == [category]


def test_evaluator_failures_are_counted_apart_from_causes() -> None:
    results = [
        recorded("two", "evaluator", failing=("zeta", "alpha"), passing=("fine",)),
        recorded("one", "evaluator", failing=("zeta",)),
        recorded("down", "provider:server", broken="x"),
        recorded("good", passing=("fine",)),
    ]
    block = side(results)
    assert (block["recorded_cases"], block["errored_cases"]) == (4, 3)
    assert block["by_cause"] == [
        {"cause": "evaluator", "total": 2, "case_ids": ["one", "two"]},
        {"cause": "provider:server", "total": 1, "case_ids": ["down"]},
    ]
    assert block["evaluator_failures"] == [
        {"evaluator": "alpha", "total": 1, "case_ids": ["two"]},
        {"evaluator": "zeta", "total": 2, "case_ids": ["one", "two"]},
    ]
    assert sum(entry["total"] for entry in block["by_cause"]) == block["errored_cases"]


def test_the_order_of_the_results_does_not_matter() -> None:
    results = [
        recorded("b", "evaluator", failing=("y", "x")),
        recorded("c", "provider:timeout", broken="x"),
        recorded("a", "evaluator", failing=("x",)),
    ]
    assert render_json(side(results)) == render_json(side(results[::-1]))


def test_results_not_supplied_are_unknown_and_none_recorded_is_zero() -> None:
    assert side(None) == {
        "status": "unknown", "reason": None, "run_status": None, **NOT_COUNTED
    }  # fmt: skip
    assert side([]) == {
        "status": "no_applicable_results", "reason": None, "run_status": None,
        "recorded_cases": 0, **NOTHING_FAILED,
    }  # fmt: skip
    assert side([recorded("a", passing=("exact",))]) == {
        "status": "evaluated", "reason": None, "run_status": None,
        "recorded_cases": 1, **NOTHING_FAILED,
    }  # fmt: skip


def test_a_partial_run_reports_only_what_was_recorded() -> None:
    failed = record("r", "h").model_copy(update={"status": RunStatus.FAILED})
    block = side([recorded("a", "provider:timeout", broken="x")], failed)
    assert (block["status"], block["run_status"]) == ("evaluated", "failed")
    assert (block["recorded_cases"], block["errored_cases"]) == (1, 1)
    assert side(None, failed)["errored_cases"] is None


def test_without_a_comparison_the_baseline_was_not_evaluated() -> None:
    block = build_explanation(None, results=[], baseline_results=[recorded("a")])["errors"]
    assert block["baseline"] == {
        "status": "not_evaluated", "reason": "not_compared", "run_status": None, **NOT_COUNTED
    }  # fmt: skip


def test_each_side_of_a_comparison_is_reported_from_its_own_results() -> None:
    found = judge(passes(20), passes(20))
    block = build_explanation(
        found,
        run=record("new", "h"),
        baseline=record("old", "h"),
        results=[recorded("n", "provider:server", broken="x"), recorded("m")],
        baseline_results=[recorded("o", "prompt_render", broken="x")],
    )["errors"]
    assert list(block) == ["baseline", "candidate"]
    assert block["baseline"]["recorded_cases"] == 1
    assert block["baseline"]["by_cause"][0]["cause"] == "prompt_render"
    assert block["candidate"]["recorded_cases"] == 2
    assert block["candidate"]["by_cause"][0]["case_ids"] == ["n"]
    assert block["candidate"]["run_status"] == block["baseline"]["run_status"] == "completed"


@pytest.mark.parametrize(("results", "old"), [([], None), (None, [])])
def test_one_side_missing_its_results_does_not_affect_the_other(
    results: list[CaseResult] | None, old: list[CaseResult] | None
) -> None:
    found = judge(passes(20), passes(20))
    block = build_explanation(found, results=results, baseline_results=old)["errors"]
    for name, supplied in (("candidate", results), ("baseline", old)):
        expected = "unknown" if supplied is None else "no_applicable_results"
        assert block[name]["status"] == expected
        assert block[name]["errored_cases"] == (None if supplied is None else 0)


def test_no_message_or_content_reaches_the_errors_block() -> None:
    marker = "SECRET-4c1d"
    score = Score(
        evaluator=EvaluatorRef(evaluator_id="exact", version="1"),
        value=0.0, reason=marker, detail=marker, error=marker,
    )  # fmt: skip
    results = [
        CaseResult(
            case_id="a",
            generation=GenerationResult(provider="mock", requested_model="m", text=marker),
            scores=(score,),
            error_category="evaluator",
        ),
        recorded("b", "provider:unknown", broken=marker),
    ]
    assert marker not in render_json(side(results))


def test_supplying_results_changes_only_the_errors_block() -> None:
    found = mixed_states()
    without = build_explanation(found)
    with_them = build_explanation(found, results=[recorded("a")], baseline_results=[])
    assert list(with_them) == list(without)
    assert list(with_them)[-2] == "errors"
    assert {k: v for k, v in with_them.items() if k != "errors"} == {
        k: v for k, v in without.items() if k != "errors"
    }


def test_only_the_case_status_decides_what_is_errored() -> None:
    mislabelled = [
        recorded("failed", "evaluator", failing=()),
        recorded("scored", "provider:server", passing=("exact",)),
    ]
    assert [r.status for r in mislabelled] == [CaseStatus.FAILED, CaseStatus.FAILED]
    errored = [
        recorded("timeout", "provider:timeout", broken="x"),
        recorded("bare", broken="x"),
        recorded("scoring", "evaluator", failing=("a", "b")),
    ]
    block = side([*mislabelled, *errored])
    assert (block["recorded_cases"], block["errored_cases"]) == (5, 3)
    assert block["by_cause"] == [
        {"cause": "evaluator", "total": 1, "case_ids": ["scoring"]},
        {"cause": "provider:timeout", "total": 1, "case_ids": ["timeout"]},
        {"cause": "unspecified", "total": 1, "case_ids": ["bare"]},
    ]
    listed = [case_id for entry in block["by_cause"] for case_id in entry["case_ids"]]
    assert sorted(listed) == sorted(r.case_id for r in errored)  # each exactly once
    assert sum(entry["total"] for entry in block["by_cause"]) == block["errored_cases"]
