"""Run lifecycle: creating runs, status transitions, and recording case results and metrics."""

import hashlib
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from sentinelqa.core.exceptions import ConflictError
from sentinelqa.core.pii import redact_text
from sentinelqa.domain.evaluation import RunMetrics
from sentinelqa.domain.runs import CaseResult, RunConfig, RunRecord, RunStatus
from sentinelqa.services.ports import RunRepository

_TRANSITIONS: dict[RunStatus, frozenset[RunStatus]] = {
    RunStatus.PENDING: frozenset({RunStatus.RUNNING, RunStatus.FAILED}),
    RunStatus.RUNNING: frozenset({RunStatus.COMPLETED, RunStatus.FAILED}),
    RunStatus.COMPLETED: frozenset(),
    RunStatus.FAILED: frozenset(),
}


def _redacted(result: CaseResult) -> CaseResult:
    generation = result.generation
    return result.model_copy(
        update={
            "generation": generation.model_copy(update={"text": redact_text(generation.text)}),
            "scores": tuple(
                s.model_copy(update={"detail": redact_text(s.detail)}) if s.detail else s
                for s in result.scores
            ),
        }
    )


def without_content(result: CaseResult) -> CaseResult:
    """Drop the response text and any score detail that may quote it."""
    return result.model_copy(
        update={
            "generation": result.generation.model_copy(update={"text": ""}),
            "scores": tuple(s.model_copy(update={"detail": None}) for s in result.scores),
        }
    )


class RunService:
    def __init__(
        self,
        runs: RunRepository,
        *,
        store_response_content: bool = False,
        redact_pii: bool = False,
    ) -> None:
        self._runs = runs
        self._store_content = store_response_content
        self._redact_pii = redact_pii

    def create(self, config: RunConfig) -> RunRecord:
        run = RunRecord(
            run_id=uuid.uuid4().hex,
            config=config,
            status=RunStatus.PENDING,
            created_at=datetime.now(UTC),
        )
        self._runs.add(run)
        return run

    def get(self, run_id: str) -> RunRecord:
        return self._runs.get(run_id)

    def transition(self, run_id: str, status: RunStatus) -> RunRecord:
        current = self._runs.get(run_id).status
        if status not in _TRANSITIONS[current]:
            raise ConflictError(f"cannot move run from {current.value} to {status.value}")
        finished = status in {RunStatus.COMPLETED, RunStatus.FAILED}
        self._runs.set_status(run_id, status, datetime.now(UTC) if finished else None)
        return self._runs.get(run_id)

    def record(self, run_id: str, result: CaseResult) -> None:
        """Persist a case result; response text and score detail are dropped unless enabled."""
        if self._runs.get(run_id).status is not RunStatus.RUNNING:
            raise ConflictError("results can only be recorded on a running run")
        if self._redact_pii:
            result = _redacted(
                result
            )  # before hashing: a short answer can be guessed from its hash
        if result.generation.ok:
            digest = hashlib.sha256(result.generation.text.encode("utf-8")).hexdigest()
            result = result.model_copy(update={"output_sha256": digest})
        if not self._store_content:
            result = without_content(result)
        self._runs.add_case_result(run_id, result)

    def set_metrics(self, run_id: str, metrics: RunMetrics) -> None:
        self._runs.set_metrics(run_id, metrics.model_dump(mode="json"))

    def add_completed(self, run: RunRecord, results: Sequence[CaseResult]) -> None:
        """Store a finished run from elsewhere, all or nothing. Repeating it changes nothing."""
        self._runs.add_completed(run, results)

    def results(self, run_id: str) -> list[CaseResult]:
        return self._runs.case_results(run_id)
