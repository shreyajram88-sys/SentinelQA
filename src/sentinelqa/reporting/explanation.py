"""Lay out why a comparison reached its verdict, using only what the engine produced.

Nothing here tests, decides or recalculates: numbers are copied from the comparison, and the
derived limits come from the engine's own functions. A value the engine did not produce is null.
"""

from typing import Any

from sentinelqa.domain.evaluation import (
    Analysis,
    Comparison,
    MetricDelta,
    MetricTest,
    RegressionPolicy,
)
from sentinelqa.engine.regression_detector import (
    PASS_RATE,
    REFERENCE_LEVEL,
    category_thresholds,
    unevaluated_limit,
)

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


def build_explanation(comparison: Comparison | None) -> dict[str, Any]:
    """The `explanation` section of a report. A run that was not compared has no verdict."""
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
