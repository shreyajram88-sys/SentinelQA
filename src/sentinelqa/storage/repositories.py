"""SQLAlchemy implementations of the service-layer repository ports."""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import Engine, select
from sqlalchemy.exc import IntegrityError as SQLIntegrityError
from sqlalchemy.orm import Session

from sentinelqa.core.exceptions import ConflictError, IntegrityError, NotFoundError
from sentinelqa.domain.datasets import DatasetVersion
from sentinelqa.domain.evaluation import Baseline, Comparison
from sentinelqa.domain.prompts import PromptVersion
from sentinelqa.domain.runs import CaseResult, RunConfig, RunRecord, RunStatus
from sentinelqa.storage.models import (
    BaselineRow,
    CaseResultRow,
    ComparisonRow,
    DatasetVersionRow,
    EvaluationRunRow,
    PromptVersionRow,
)

_Row = type[DatasetVersionRow] | type[PromptVersionRow]


def _utc(value: datetime) -> datetime:
    # SQLite drops the timezone; everything is written as UTC.
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _find_version(
    session: Session, table: _Row, name: str, content_hash: str | None
) -> DatasetVersionRow | PromptVersionRow | None:
    query = select(table).where(table.name == name)
    if content_hash is not None:
        query = query.where(table.content_hash == content_hash)
    row = session.scalars(query.order_by(table.id.desc()).limit(1)).first()
    return cast("DatasetVersionRow | PromptVersionRow | None", row)


class SqlCatalogRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def add_dataset(self, dataset: DatasetVersion) -> None:
        self._add(DatasetVersionRow, dataset)

    def add_prompt(self, prompt: PromptVersion) -> None:
        self._add(PromptVersionRow, prompt)

    def _add(self, table: _Row, version: DatasetVersion | PromptVersion) -> None:
        """Insert once; registering identical content again changes nothing."""
        with Session(self._engine) as session:
            if _find_version(session, table, version.name, version.content_hash):
                return
            session.add(
                table(
                    name=version.name,
                    content_hash=version.content_hash,
                    payload=version.model_dump(mode="json"),
                    created_at=datetime.now(UTC),
                )
            )
            try:
                session.commit()
            except SQLIntegrityError:
                # Another writer inserted the same (name, hash) first.
                session.rollback()

    def get_dataset(self, name: str, content_hash: str | None = None) -> DatasetVersion:
        """Return the exact version, or the most recently registered new content."""
        with Session(self._engine) as session:
            row = _find_version(session, DatasetVersionRow, name, content_hash)
            if row is None:
                raise NotFoundError(f"dataset not found: {name}")
            version = DatasetVersion.model_validate(row.payload)
            _verify(version.content_hash, row.content_hash, name)
            return version

    def get_prompt(self, name: str, content_hash: str | None = None) -> PromptVersion:
        with Session(self._engine) as session:
            row = _find_version(session, PromptVersionRow, name, content_hash)
            if row is None:
                raise NotFoundError(f"prompt not found: {name}")
            version = PromptVersion.model_validate(row.payload)
            _verify(version.content_hash, row.content_hash, name)
            return version


def _verify(actual: str, recorded: str, name: str) -> None:
    if actual != recorded:
        raise IntegrityError(f"stored content of '{name}' does not match its hash")


class SqlRunRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def add(self, run: RunRecord) -> None:
        with Session(self._engine) as session:
            self._insert(session, run)
            session.commit()

    def add_completed(self, run: RunRecord, results: Sequence[CaseResult]) -> None:
        with Session(self._engine) as session:
            if session.get(EvaluationRunRow, run.run_id) is None:
                self._insert(session, run)
                session.flush()  # the case results refer to the run
                session.add_all(
                    CaseResultRow(
                        run_id=run.run_id, case_id=r.case_id, payload=r.model_dump(mode="json")
                    )
                    for r in results
                )
                session.commit()
                return
        if self.get(run.run_id) != run:
            raise ConflictError(f"a different run is already stored as {run.run_id}")

    @staticmethod
    def _insert(session: Session, run: RunRecord) -> None:
        config = run.config
        dataset = _find_version(
            session, DatasetVersionRow, config.dataset_name, config.dataset_hash
        )
        prompt = _find_version(session, PromptVersionRow, config.prompt_name, config.prompt_hash)
        if dataset is None or prompt is None:
            raise NotFoundError("run refers to an unregistered dataset or prompt version")
        session.add(
            EvaluationRunRow(
                id=run.run_id,
                dataset_version_id=dataset.id,
                prompt_version_id=prompt.id,
                config=config.model_dump(mode="json"),
                status=run.status.value,
                created_at=run.created_at,
                completed_at=run.completed_at,
                metrics=run.model_dump(mode="json")["metrics"],
            )
        )

    def get(self, run_id: str) -> RunRecord:
        with Session(self._engine) as session:
            row = self._row(session, run_id)
            return RunRecord(
                run_id=row.id,
                config=RunConfig.model_validate(row.config),
                status=RunStatus(row.status),
                created_at=_utc(row.created_at),
                completed_at=_utc(row.completed_at) if row.completed_at else None,
                metrics=row.metrics,
            )

    def set_status(
        self, run_id: str, status: RunStatus, completed_at: datetime | None = None
    ) -> None:
        with Session(self._engine) as session:
            row = self._row(session, run_id)
            row.status = status.value
            row.completed_at = completed_at
            session.commit()

    def set_metrics(self, run_id: str, metrics: dict[str, Any]) -> None:
        with Session(self._engine) as session:
            self._row(session, run_id).metrics = metrics
            session.commit()

    def add_case_result(self, run_id: str, result: CaseResult) -> None:
        with Session(self._engine) as session:
            self._row(session, run_id)
            session.add(
                CaseResultRow(
                    run_id=run_id, case_id=result.case_id, payload=result.model_dump(mode="json")
                )
            )
            try:
                session.commit()
            except SQLIntegrityError:
                raise ConflictError(f"case already recorded: {result.case_id}") from None

    def case_results(self, run_id: str) -> list[CaseResult]:
        query = (
            select(CaseResultRow)
            .where(CaseResultRow.run_id == run_id)
            .order_by(CaseResultRow.case_id)
        )
        with Session(self._engine) as session:
            return [CaseResult.model_validate(row.payload) for row in session.scalars(query)]

    @staticmethod
    def _row(session: Session, run_id: str) -> EvaluationRunRow:
        row = session.get(EvaluationRunRow, run_id)
        if row is None:
            raise NotFoundError(f"run not found: {run_id}")
        return row


class SqlComparisonRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def set_baseline(self, baseline: Baseline, *, replace: bool) -> None:
        with Session(self._engine) as session:
            row = session.get(BaselineRow, baseline.name)
            if row is not None and not replace:
                raise ConflictError(f"baseline already exists: {baseline.name}")
            if row is None:
                row = BaselineRow(name=baseline.name)
                session.add(row)
            row.run_id = baseline.run_id
            row.created_at = datetime.now(UTC)
            session.commit()

    def get_baseline(self, name: str) -> Baseline:
        with Session(self._engine) as session:
            row = session.get(BaselineRow, name)
            if row is None:
                raise NotFoundError(f"baseline not found: {name}")
            return Baseline(name=row.name, run_id=row.run_id)

    def add_comparison(self, comparison: Comparison) -> None:
        with Session(self._engine) as session:
            session.add(
                ComparisonRow(
                    baseline_run_id=comparison.baseline_run_id,
                    candidate_run_id=comparison.candidate_run_id,
                    verdict=comparison.verdict.value,
                    payload=comparison.model_dump(mode="json"),
                    created_at=datetime.now(UTC),
                )
            )
            session.commit()

    def comparisons(self, candidate_run_id: str) -> list[Comparison]:
        query = (
            select(ComparisonRow)
            .where(ComparisonRow.candidate_run_id == candidate_run_id)
            .order_by(ComparisonRow.id)
        )
        with Session(self._engine) as session:
            return [Comparison.model_validate(row.payload) for row in session.scalars(query)]
