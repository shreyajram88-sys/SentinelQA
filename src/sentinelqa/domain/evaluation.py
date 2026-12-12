"""Evaluation suite, metric and comparison models."""

from enum import StrEnum
from typing import Self

from pydantic import Field, model_validator

from sentinelqa.domain.base import FrozenModel, JsonObject
from sentinelqa.domain.runs import Verdict
from sentinelqa.domain.statistics import Exclusion, Interval

# practical thresholds, confirmed by an exact McNemar test on paired cases
COMPARISON_METHOD = "paired_threshold"


class EvaluatorSpec(FrozenModel):
    """One configured evaluator. `id` names its metric."""

    id: str = Field(min_length=1, max_length=100)
    type: str = Field(min_length=1)
    config: JsonObject = Field(default_factory=dict, validate_default=True)


class RegressionPolicy(FrozenModel):
    """Thresholds on absolute differences of rates (0.05 means five percentage points).

    These are practical tolerances, not statistical tests.
    """

    max_pass_rate_drop: float = Field(default=0.05, ge=0, le=1)
    max_metric_drop: float = Field(default=0.05, ge=0, le=1)
    metric_max_drop: dict[str, float] = Field(default_factory=dict)
    min_improvement: float = Field(default=0.05, gt=0, le=1)
    min_cases: int = Field(default=10, ge=1)
    max_error_rate: float = Field(default=0.0, ge=0, le=1)
    allow_model_change: bool = False
    allow_parameter_change: bool = False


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
        if any(not 0 <= value <= 1 for value in self.policy.metric_max_drop.values()):
            raise ValueError("metric_max_drop values must be between 0 and 1")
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
    mean_latency_ms: float | None = None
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


class Analysis(FrozenModel):
    classification: Classification
    significance_level: float
    paired_cases: int = 0
    excluded: tuple[Exclusion, ...] = ()
    metrics: tuple[MetricTest, ...] = ()
    categories: tuple[CategoryResult, ...] = ()
    drift: DriftSummary | None = None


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
