"""Lay out why a comparison reached its verdict, using only what the engine produced.

Nothing here tests, decides or recalculates: numbers are copied from the comparison, and the
derived limits come from the engine's own functions. A value the engine did not produce is null.
"""

from typing import Any

from sentinelqa.domain.evaluation import (
    Analysis,
    CategoryResult,
    Comparison,
    MetricDelta,
    MetricTest,
    RegressionPolicy,
)
from sentinelqa.domain.runs import CaseResult, CaseStatus, RunRecord
from sentinelqa.domain.statistics import Exclusion, Observation
from sentinelqa.engine.regression_detector import (
    PASS_RATE,
    REFERENCE_LEVEL,
    category_thresholds,
    unevaluated_limit,
)
from sentinelqa.reporting.measurements import build_measurements

INTERVAL_METHOD = "newcombe"
_WARNING = "warning: "
# Codes of `Comparison.inconclusive_causes`. An unknown code is shown as it is.
CAUSE_LABELS = {
    "not_significant": "not enough statistical evidence",
    "excluded_cases": "unevaluated cases",
    "offsetting_changes": "too many newly failing cases",
    "measurement": "measurement gate without a clear result",
    "missing_cases": "missing results",
    "execution_errors": "execution errors",
    "insufficient_data": "too few cases",
    "incomplete_run": "a run did not complete",
    "dataset_changed": "the dataset changed",
    "evaluator_changed": "the evaluators changed",
    "config_changed": "the run configuration changed",
    "missing_metric": "a metric is missing",
    "invalid_results": "the stored results cannot be paired",
}


def build_explanation(
    comparison: Comparison | None,
    *,
    run: RunRecord | None = None,
    baseline: RunRecord | None = None,
    results: list[CaseResult] | None = None,
    baseline_results: list[CaseResult] | None = None,
) -> dict[str, Any]:
    """The `explanation` section of a report. A run that was not compared has no verdict.

    The run records show the status of each run and tell an unchanged dataset from one with no
    drift summary. The case results are used to count execution errors and to say what the
    stored run totals cover.
    """
    if comparison is None:
        return {
            "compared": False,
            "verdict": None,
            "classification": None,
            "causes": [],
            "reasons": [],
            "thresholds": None,
            "metrics_evaluated": False,
            "metrics": [],
            "categories": _categories(None),
            "drift": _drift(None, run, baseline),
            "exclusions": _exclusions(None),
            "errors": {
                # Without a comparison there is no baseline to look at.
                "baseline": _not_counted("not_evaluated", "not_compared", baseline),
                "candidate": _errors(results, run),
            },
            "measurements": build_measurements(
                None,
                run=run,
                baseline=baseline,
                results=results,
                baseline_results=baseline_results,
            ),
        }
    analysis = comparison.analysis
    return {
        "compared": True,
        "verdict": comparison.verdict.value,
        "classification": analysis.classification.value if analysis else None,
        "causes": [
            {"code": code, "label": CAUSE_LABELS.get(code, code)}
            for code in comparison.inconclusive_causes
        ],
        # The engine's sentences, unchanged and in its order. It marks warnings by prefix.
        "reasons": [
            {"text": text, "is_warning": text.startswith(_WARNING)} for text in comparison.reasons
        ],
        "thresholds": _thresholds(comparison.policy, analysis),
        # True only if the engine tested them: deltas can exist without any test.
        "metrics_evaluated": bool(analysis and analysis.metrics),
        "metrics": _metrics(comparison),
        "categories": _categories(comparison),
        "drift": _drift(comparison, run, baseline),
        "exclusions": _exclusions(comparison),
        "errors": {
            "baseline": _errors(baseline_results, baseline),
            "candidate": _errors(results, run),
        },
        "measurements": build_measurements(
            comparison,
            run=run,
            baseline=baseline,
            results=results,
            baseline_results=baseline_results,
        ),
    }


def _thresholds(policy: RegressionPolicy, analysis: Analysis | None) -> dict[str, Any]:
    """The policy as recorded, and the limits the engine derives from it.

    Whether a user wrote a value is not stored, so a value is only said to equal the default
    or not.
    """
    fields = type(policy).model_fields
    settings = {}
    for name, field in fields.items():
        value = getattr(policy, name)
        settings[name] = {
            "value": dict(sorted(value.items())) if isinstance(value, dict) else value,
            "equals_default": value == field.get_default(call_default_factory=True),
        }
    level = policy.significance_level
    confirmed, unconfirmed = category_thresholds(policy)
    categories = len(analysis.categories) if analysis else 0
    return {
        "policy": settings,
        "derived": {
            # An adjusted p-value is compared with this level; for evaluators and categories
            # it already includes the split between them and the pass rate.
            "significance_level": level,
            "interval_confidence": 1 - level,
            "raw_evidence_level": max(level, REFERENCE_LEVEL),
            "category_confirmed_drop": confirmed,
            "category_unconfirmed_drop": unconfirmed,
            # Null when the comparison stopped before categories were looked at.
            "category_rules_applied": categories > 1 if categories else None,
        },
    }


def _metrics(comparison: Comparison) -> list[dict[str, Any]]:
    """The pass rate and each evaluator that has a difference, with its test if there is one."""
    analysis = comparison.analysis
    tests = {test.metric: test for test in analysis.metrics} if analysis else {}
    return [
        _metric(delta, tests.get(delta.metric), comparison.policy, analysis)
        for delta in comparison.deltas
    ]


def _metric(
    delta: MetricDelta,
    test: MetricTest | None,
    policy: RegressionPolicy,
    analysis: Analysis | None,
) -> dict[str, Any]:
    interval = None
    if test and analysis:
        interval = {
            "low": test.interval.low,
            "high": test.interval.high,
            "confidence": 1 - analysis.significance_level,
            "method": INTERVAL_METHOD,
        }
    return {
        "name": delta.metric,
        "kind": "overall" if delta.metric == PASS_RATE else "evaluator",
        "pairs": test.pairs if test else None,
        "baseline_rate": delta.baseline,
        "candidate_rate": delta.candidate,
        "difference": delta.delta,
        "allowed_drop": delta.allowed_drop,
        # A lower number is an observation. Only the engine's flag means a regression.
        "observed_decline": delta.delta < 0,
        "confirmed_regression": delta.regressed,
        "p_value": test.p_value if test else None,
        "adjusted_p_value": test.adjusted_p_value if test else None,
        "interval": interval,
        "worst_case_difference": test.worst_case_difference if test else None,
        "unevaluated_limit": unevaluated_limit(policy, delta.allowed_drop),
    }


def _categories(comparison: Comparison | None) -> dict[str, Any]:
    """The engine's per-category results, in its order, and why there may be none."""
    reason = None
    items: list[dict[str, Any]] = []
    if comparison is None:
        status, reason = "not_evaluated", "not_compared"
    elif comparison.analysis is None:
        status = "unknown"
    else:
        items = [_category(result) for result in comparison.analysis.categories]
        if not items:
            status, reason = "not_evaluated", "comparison_stopped"
        elif len(items) == 1:
            # Rates exist, but the engine applies no category rule to a single category.
            status, reason = "no_applicable_results", "single_category"
        else:
            status = "evaluated"
    return {"status": status, "reason": reason, "items": items}


def _category(result: CategoryResult) -> dict[str, Any]:
    difference = result.difference
    return {
        "name": result.category,
        "status": "paired" if result.pairs else "no_paired_cases",
        "pairs": result.pairs,
        "excluded": result.excluded,
        "baseline_rate": result.baseline_rate,
        "candidate_rate": result.candidate_rate,
        "difference": difference,
        "p_value": result.p_value,
        "adjusted_p_value": result.adjusted_p_value,
        "observed_decline": None if difference is None else difference < 0,
        # The engine does not record which category confirmed a regression.
        "confirmed_regression": None,
    }


def _drift(
    comparison: Comparison | None, run: RunRecord | None, baseline: RunRecord | None
) -> dict[str, Any]:
    """How the two datasets differ. Nothing is listed unless the engine summarised it."""
    empty = {"added": None, "removed": None, "changed": None, "category_counts": None}
    if comparison is None:
        return {"status": "not_compared", **empty}
    summary = comparison.analysis.drift if comparison.analysis else None
    if summary:
        return {
            "status": "changed",
            "added": list(summary.added),
            "removed": list(summary.removed),
            "changed": list(summary.changed),
            "category_counts": {
                "baseline": dict(sorted(summary.baseline_categories.items())),
                "candidate": dict(sorted(summary.candidate_categories.items())),
            },
        }
    # No summary does not mean no drift. Only equal hashes of the compared runs show that.
    unchanged = (
        run is not None
        and baseline is not None
        and (run.run_id, baseline.run_id)
        == (comparison.candidate_run_id, comparison.baseline_run_id)
        # Two empty hashes are equal but identify nothing.
        and bool(run.config.dataset_hash)
        and run.config.dataset_hash == baseline.config.dataset_hash
    )
    return {"status": "unchanged" if unchanged else "unknown", **empty}


def _exclusions(comparison: Comparison | None) -> dict[str, Any]:
    """Whole cases without a pass or fail on both sides, as the engine listed them.

    Counts are null, not zero, when the cases were never paired.
    """
    status, reason = "evaluated", None
    analysis = comparison.analysis if comparison else None
    if comparison is None:
        status, reason = "not_evaluated", "not_compared"
    elif analysis is None:
        status = "unknown"
    elif not (analysis.paired_cases or analysis.excluded):
        # Every matched case is either paired or excluded, so none were matched.
        status, reason = "not_evaluated", analysis.classification.value
    if analysis is None or status != "evaluated":
        return {
            "status": status,
            "reason": reason,
            "paired": None,
            "total": None,
            "previously_passing_now_excluded": None,
            "items": None,
        }
    return {
        "status": status,
        "reason": reason,
        "paired": analysis.paired_cases,
        "total": len(analysis.excluded),
        "previously_passing_now_excluded": sum(map(_was_passing, analysis.excluded)),
        "items": [
            {
                "case_id": item.case_id,
                "category": item.category,
                "baseline": item.baseline.value,
                "candidate": item.candidate.value,
            }
            for item in analysis.excluded
        ],
    }


def _was_passing(item: Exclusion) -> bool:
    gone = (Observation.ERRORED, Observation.MISSING)
    return item.baseline is Observation.PASSED and item.candidate in gone


def _errors(results: list[CaseResult] | None, run: RunRecord | None) -> dict[str, Any]:
    """Execution errors among the recorded results of one run, as codes and ids only.

    A run that stopped early has fewer results than its dataset has cases.
    """
    if results is None:
        return _not_counted("unknown", None, run)
    causes: dict[str, list[str]] = {}
    failures: dict[str, list[str]] = {}
    errored = 0
    for result in results:
        if result.status is CaseStatus.ERRORED:
            errored += 1
            # The recorded category only: the error kind of a generation is not the cause.
            causes.setdefault(result.error_category or "unspecified", []).append(result.case_id)
        for name in {score.evaluator.evaluator_id for score in result.scores if score.error}:
            failures.setdefault(name, []).append(result.case_id)
    return {
        "status": "evaluated" if results else "no_applicable_results",
        "reason": None,
        "run_status": run.status.value if run else None,
        "recorded_cases": len(results),
        "errored_cases": errored,
        "by_cause": _grouped("cause", causes),
        "evaluator_failures": _grouped("evaluator", failures),
    }


def _not_counted(status: str, reason: str | None, run: RunRecord | None) -> dict[str, Any]:
    """Counts that cannot be established are null, never zero."""
    return {
        "status": status,
        "reason": reason,
        "run_status": run.status.value if run else None,
        "recorded_cases": None,
        "errored_cases": None,
        "by_cause": None,
        "evaluator_failures": None,
    }


def _grouped(key: str, groups: dict[str, list[str]]) -> list[dict[str, Any]]:
    return [
        {key: name, "total": len(ids), "case_ids": sorted(ids)}
        for name, ids in sorted(groups.items())
    ]
