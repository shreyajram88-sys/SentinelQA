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


class RunRecord(FrozenModel):
    run_id: str
    config: RunConfig
    status: RunStatus
    created_at: datetime
    completed_at: datetime | None = None


class Score(FrozenModel):
    evaluator: EvaluatorRef
    value: float
    passed: bool | None = None
    detail: str | None = None


class CaseResult(FrozenModel):
    case_id: str
    generation: GenerationResult
    scores: tuple[Score, ...] = ()
