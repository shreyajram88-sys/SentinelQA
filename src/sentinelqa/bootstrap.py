"""Composition root: the only place where services meet concrete adapters."""

from dataclasses import dataclass

from sqlalchemy import Engine

from sentinelqa.core.config import Settings
from sentinelqa.services.catalog import CatalogService
from sentinelqa.services.evaluation import EvaluationService
from sentinelqa.services.runs import RunService
from sentinelqa.storage.database import create_database_engine
from sentinelqa.storage.repositories import (
    SqlCatalogRepository,
    SqlComparisonRepository,
    SqlRunRepository,
)


@dataclass(frozen=True)
class Services:
    catalog: CatalogService
    runs: RunService
    evaluation: EvaluationService
    engine: Engine

    def close(self) -> None:
        """Release pooled database connections."""
        self.engine.dispose()


def build_services(settings: Settings) -> Services:
    """Wire services. The schema must already be migrated."""
    engine = create_database_engine(settings)
    catalog = CatalogService(SqlCatalogRepository(engine))
    runs = RunService(
        SqlRunRepository(engine),
        store_response_content=settings.store_response_content,
        redact_pii=settings.redact_pii,
    )
    return Services(
        catalog=catalog,
        runs=runs,
        evaluation=EvaluationService(catalog, runs, SqlComparisonRepository(engine)),
        engine=engine,
    )
