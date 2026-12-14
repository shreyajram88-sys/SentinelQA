"""The report's explanation repeats the engine's verdict and evidence; it decides nothing."""

import json
import math
from typing import Any

import pytest
from test_measurement_gates import calls, change
from test_measurement_gates import judge as judge_calls
from test_regression_detector import State, errors, fails, judge, passes

from sentinelqa.cli import gate_output
from sentinelqa.domain.evaluation import Classification, Comparison, RegressionPolicy
from sentinelqa.domain.runs import Verdict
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
