"""Evaluation suite, metric and comparison models."""

from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import (
    Field,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
    model_validator,
)

from sentinelqa.domain.base import FrozenModel, JsonObject
from sentinelqa.domain.runs import Verdict
from sentinelqa.domain.statistics import Exclusion, Interval, Metric

# practical thresholds, confirmed by an exact McNemar test on paired cases
COMPARISON_METHOD = "paired_threshold"


class EvaluatorSpec(FrozenModel):
    """One configured evaluator. `id` names its metric."""

    id: str = Field(min_length=1, max_length=100)
    type: str = Field(min_length=1)
    config: JsonObject = Field(default_factory=dict, validate_default=True)


# Policy values are strict: a boolean or a quoted number is a mistake, not a value.
Share = Annotated[float, Field(ge=0, le=1, strict=True)]
Flag = Annotated[bool, Field(strict=True)]

# Fields added after the first release. They are saved only when changed, so that runs using
# the defaults stay readable by earlier versions.
_SAVED_WHEN_SET = (
    "significance_level",
    "category_max_drop",
    "max_unevaluated_passing_rate",
    "max_newly_failing_rate",
    "max_relative_increase",
)


class RegressionPolicy(FrozenModel):
    """Thresholds on absolute differences of rates (0.05 means five percentage points).

    These are practical tolerances, not statistical tests.
    """

    max_pass_rate_drop: Share = 0.05
    max_metric_drop: Share = 0.05
    metric_max_drop: dict[str, Share] = Field(default_factory=dict)
    min_improvement: float = Field(default=0.05, gt=0, le=1, strict=True)
    min_cases: int = Field(default=10, ge=1, strict=True)
    max_error_rate: Share = 0.0
    allow_model_change: Flag = False
    allow_parameter_change: Flag = False
    significance_level: float = Field(default=0.05, ge=0.001, le=0.1, strict=True)
    # Unset: confirmed declines use max_pass_rate_drop, unconfirmed ones max(that, 0.10).
    # Set: this one value replaces both.
    category_max_drop: Share | None = None
    # Unset: the stricter of the slice's tolerance and 0.05. Set: used exactly.
    max_unevaluated_passing_rate: Share | None = None
    max_newly_failing_rate: Share | None = None  # unset: offsetting changes only warn
    # Opt-in gates on lower-is-better measurements: metric name to largest relative increase.
    max_relative_increase: dict[str, Annotated[float, Field(ge=0, strict=True)]] = Field(
        default_factory=dict
    )

    @field_validator("max_relative_increase")
    @classmethod
    def known_metrics(cls, limits: dict[str, float]) -> dict[str, float]:
        unknown = sorted(set(limits) - {metric.value for metric in Metric})
        if unknown:
            raise ValueError(f"unknown measurement(s): {unknown}")
        return limits

    @model_serializer(mode="wrap")
    def _omit_unchanged(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        fields = type(self).model_fields
        for name in _SAVED_WHEN_SET:
            if getattr(self, name) == fields[name].get_default(call_default_factory=True):
                data.pop(name, None)
        return data


class EvaluationSuite(FrozenModel):
    name: str = Field(min_length=1, max_length=200)
    evaluators: tuple[EvaluatorSpec, ...] = Field(min_length=1)
    policy: RegressionPolicy = Field(default_factory=RegressionPolicy)
    mock_behaviour: str | None = None

    @model_validator(mode="after")
    def consistent_ids(self) -> Self:
        ids = [spec.id for spec in self.evaluators]
        if len(ids) != len(set(ids)):
            raise ValueError("evaluator ids must be unique")
        if "pass_rate" in ids:
            raise ValueError("'pass_rate' is reserved for the overall metric")
        unknown = set(self.policy.metric_max_drop) - set(ids)
        if unknown:
            raise ValueError(f"metric_max_drop names unknown evaluators: {sorted(unknown)}")
        return self


class RunMetrics(FrozenModel):
    total: int
    passed: int
    failed: int
    errored: int
    provider_errors: int = 0
    evaluator_errors: int = 0
    render_errors: int = 0
    pass_rate: float | None  # over cases that could be evaluated
    error_rate: float
    evaluator_pass_rates: dict[str, float | None]
    mean_latency_ms: float | None = None  # successful uncached calls; None if there were none
    total_tokens: int | None = None  # None when any usage is unknown
    estimated_cost_usd: float | None = None


class MetricDelta(FrozenModel):
    metric: str
    baseline: float
    candidate: float
    delta: float
    allowed_drop: float
    regressed: bool


class Classification(StrEnum):
    """Why a comparison got its verdict, in more detail than the verdict itself."""

    REGRESSION = "regression"
    SIGNIFICANT_IMPROVEMENT = "significant_improvement"
    NO_MEANINGFUL_CHANGE = "no_meaningful_change"  # not a claim of equivalence
    INCONCLUSIVE = "inconclusive"
    INSUFFICIENT_DATA = "insufficient_data"
    INVALID_COMPARISON = "invalid_comparison"


class MetricTest(FrozenModel):
    """Paired evidence for one metric. `difference` is candidate minus baseline."""

    metric: str
    pairs: int
    difference: float
    interval: Interval
    p_value: float
    adjusted_p_value: float
    worst_case_difference: float  # if every excluded case had gone against the candidate


class CategoryResult(FrozenModel):
    category: str
    pairs: int
    excluded: int
    baseline_rate: float | None = None
    candidate_rate: float | None = None
    difference: float | None = None
    p_value: float | None = None
    adjusted_p_value: float | None = None


class DriftSummary(FrozenModel):
    """How two dataset versions differ. Case ids and category counts only, never content."""

    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()
    baseline_categories: dict[str, int]
    candidate_categories: dict[str, int]


class MeasurementResult(FrozenModel):
    """One configured gate on a lower-is-better measurement."""

    metric: str
    statistic: Literal["median_ratio", "mean_ratio"]
    limit: float  # largest allowed relative increase
    outcome: Literal["pass", "regression", "inconclusive"]
    detail: str
    pairs: int
    required_pairs: int
    unusable_cases: int
    confidence: float
    resamples: int
    seed: int
    increase: float | None = None  # relative; positive means worse
    interval: Interval | None = None


class Analysis(FrozenModel):
    classification: Classification
    significance_level: float
    paired_cases: int = 0
    excluded: tuple[Exclusion, ...] = ()
    metrics: tuple[MetricTest, ...] = ()
    categories: tuple[CategoryResult, ...] = ()
    drift: DriftSummary | None = None
    measurements: tuple[MeasurementResult, ...] = ()

    @model_serializer(mode="wrap")
    def _omit_unused(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if not self.measurements:
            data.pop("measurements", None)
        return data


class Comparison(FrozenModel):
    baseline_name: str
    baseline_run_id: str
    candidate_run_id: str
    verdict: Verdict
    method: str = COMPARISON_METHOD
    inconclusive_causes: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
    deltas: tuple[MetricDelta, ...] = ()
    newly_failing: tuple[str, ...] = ()
    newly_passing: tuple[str, ...] = ()
    policy: RegressionPolicy
    analysis: Analysis | None = None  # stored with the comparison; not part of reports yet


class Baseline(FrozenModel):
    name: str = Field(min_length=1, max_length=200)
    run_id: str
