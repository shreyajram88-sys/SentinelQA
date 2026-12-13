"""Policy validation, defaults and the significance level."""

import math

import pytest
from pydantic import ValidationError

from sentinelqa.domain.evaluation import EvaluationSuite, EvaluatorSpec, RegressionPolicy

LEGACY_KEYS = {
    "max_pass_rate_drop", "max_metric_drop", "metric_max_drop", "min_improvement", "min_cases",
    "max_error_rate", "allow_model_change", "allow_parameter_change",
}  # fmt: skip


def test_default_policy_is_saved_as_before() -> None:
    saved = RegressionPolicy().model_dump(mode="json")
    assert set(saved) == LEGACY_KEYS
    assert RegressionPolicy.model_validate(saved) == RegressionPolicy()


def test_a_changed_level_is_saved_and_reloaded() -> None:
    policy = RegressionPolicy(significance_level=0.01)
    saved = policy.model_dump(mode="json")
    assert saved["significance_level"] == 0.01
    assert RegressionPolicy.model_validate(saved) == policy


@pytest.mark.parametrize("level", [0.001, 0.01, 0.05, 0.1])
def test_accepted_levels(level: float) -> None:
    assert RegressionPolicy(significance_level=level).significance_level == level


@pytest.mark.parametrize("level", [0, 0.0009, 0.1001, 1, -0.05, math.nan, "0.05", True, None])
def test_rejected_levels(level: object) -> None:
    with pytest.raises(ValidationError):
        RegressionPolicy.model_validate({"significance_level": level})


@pytest.mark.parametrize(
    "bad",
    [
        {"max_pass_rate_drop": True},
        {"max_pass_rate_drop": "0.5"},
        {"max_metric_drop": False},
        {"metric_max_drop": {"e": "0.1"}},
        {"metric_max_drop": {"e": True}},
        {"metric_max_drop": {"e": 1.5}},
        {"min_improvement": "0.1"},
        {"min_cases": True},
        {"min_cases": "10"},
        {"min_cases": 10.5},
        {"max_error_rate": "1"},
        {"allow_model_change": "yes"},
        {"allow_model_change": 1},
        {"allow_parameter_change": "true"},
        {"unknown": 1},
    ],
)
def test_wrong_types_are_rejected(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        RegressionPolicy.model_validate(bad)


def test_whole_numbers_are_still_numbers() -> None:
    policy = RegressionPolicy.model_validate({"max_pass_rate_drop": 1, "max_error_rate": 0})
    assert (policy.max_pass_rate_drop, policy.max_error_rate) == (1.0, 0.0)


def test_suite_still_checks_metric_names() -> None:
    with pytest.raises(ValidationError, match="unknown evaluators"):
        EvaluationSuite(
            name="s",
            evaluators=(EvaluatorSpec(id="a", type="exact_match"),),
            policy=RegressionPolicy(metric_max_drop={"b": 0.1}),
        )
