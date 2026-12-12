"""Evaluation run records: everything needed to explain and replay a run."""

from datetime import datetime
from enum import StrEnum

from pydantic import Field

from sentinelqa.domain.base import FrozenModel, JsonObject
from sentinelqa.domain.generation import GenerationResult


class RunStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class Verdict(StrEnum):
    """Outcomes a comparison may produce. Decision logic arrives with Phases 2 and 3."""

    PASS = "pass"
    REGRESSION = "regression"
    IMPROVEMENT = "improvement"
    INCONCLUSIVE = "inconclusive"
    INFRA_FAILURE = "infra_failure"
    DATASET_CHANGED = "dataset_changed"
    EVALUATOR_CHANGED = "evaluator_changed"


class EvaluatorRef(FrozenModel):
    evaluator_id: str = Field(min_length=1)
    version: str = Field(min_length=1)
    config_hash: str = ""


class RunConfig(FrozenModel):
    dataset_name: str
    dataset_hash: str
    prompt_name: str
    prompt_hash: str
    provider: str
    model: str
    evaluators: tuple[EvaluatorRef, ...] = ()
    parameters: JsonObject = Field(default_factory=dict, validate_default=True)
    seed: int | None = None
    suite_name: str = ""
    dataset_version: str | None = None
    prompt_version: str | None = None
    git_commit: str | None = None
    policy: JsonObject = Field(default_factory=dict, validate_default=True)


class RunRecord(FrozenModel):
    run_id: str
    config: RunConfig
    status: RunStatus
    created_at: datetime
    completed_at: datetime | None = None
    metrics: JsonObject | None = None


class Score(FrozenModel):
    evaluator: EvaluatorRef
    value: float
    passed: bool | None = None
    reason: str = ""  # never contains response content
    detail: str | None = None  # may quote the response; dropped unless storage is on
    error: str | None = None


class CaseStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    ERRORED = "errored"


class CaseResult(FrozenModel):
    case_id: str
    generation: GenerationResult
    scores: tuple[Score, ...] = ()
    category: str = "general"
    output_sha256: str | None = None
    error_category: str | None = None

    @property
    def status(self) -> CaseStatus:
        """An execution error is never reported as a quality failure."""
        if not self.generation.ok or any(score.error for score in self.scores):
            return CaseStatus.ERRORED
        if self.scores and all(score.passed for score in self.scores):
            return CaseStatus.PASSED
        return CaseStatus.FAILED
