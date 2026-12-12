import hashlib
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import OperationalError

from sentinelqa.bootstrap import Services, build_services
from sentinelqa.cli.commands import main
from sentinelqa.core.config import Settings, get_settings
from sentinelqa.core.exceptions import ConflictError, IntegrityError, NotFoundError
from sentinelqa.domain.datasets import DatasetVersion, TestCase
from sentinelqa.domain.generation import GenerationRequest
from sentinelqa.domain.prompts import PromptVersion
from sentinelqa.domain.runs import (
    CaseResult,
    EvaluatorRef,
    RunConfig,
    RunStatus,
    Score,
)
from sentinelqa.providers.mock_provider import MockProvider
from sentinelqa.storage.database import alembic_config, upgrade_database
from sentinelqa.storage.models import Base

DATASET = DatasetVersion(name="d", cases=(TestCase(case_id="a", inputs={"text": "hi"}),))
PROMPT = PromptVersion(name="p", template="{{text}}")


def config() -> RunConfig:
    return RunConfig(
        dataset_name="d",
        dataset_hash=DATASET.content_hash,
        prompt_name="p",
        prompt_hash=PROMPT.content_hash,
        provider="mock",
        model="mock-1",
        evaluators=(EvaluatorRef(evaluator_id="exact", version="1"),),
        parameters={"temperature": 0},
    )


def case_result() -> CaseResult:
    return CaseResult(
        case_id="a",
        generation=MockProvider("private answer").generate(GenerationRequest.from_text("hi")),
        scores=(
            Score(
                evaluator=EvaluatorRef(evaluator_id="exact", version="1"),
                value=0.0,
                passed=False,
                detail="got: private answer",
            ),
        ),
    )


@pytest.fixture
def services(settings: Settings, engine: Engine) -> Iterator[Services]:
    built = build_services(settings)
    built.catalog.register_dataset(DATASET)
    built.catalog.register_prompt(PROMPT)
    yield built
    built.close()


def test_migrations_match_the_models(engine: Engine) -> None:
    with engine.connect() as connection:
        assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []


def test_migrations_downgrade_and_upgrade_again(engine: Engine) -> None:
    command.downgrade(alembic_config(engine), "base")
    assert inspect(engine).get_table_names() == ["alembic_version"]
    upgrade_database(engine)
    assert "case_results" in inspect(engine).get_table_names()


def test_versions_are_immutable_and_idempotent(services: Services, engine: Engine) -> None:
    services.catalog.register_dataset(DATASET)
    changed = DatasetVersion(name="d", cases=(TestCase(case_id="b", inputs={}),))
    services.catalog.register_dataset(changed)
    with engine.connect() as connection:
        assert connection.scalar(text("select count(*) from dataset_versions")) == 2
    assert services.catalog.dataset("d") == changed
    assert services.catalog.dataset("d", DATASET.content_hash) == DATASET
    assert services.catalog.prompt("p") == PROMPT


def test_tampered_content_is_detected(services: Services, engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text("update prompt_versions set payload = replace(payload, '{{text}}', 'x')")
        )
    with pytest.raises(IntegrityError):
        services.catalog.prompt("p")


def test_run_lifecycle_drops_content_by_default(services: Services) -> None:
    run = services.runs.create(config())
    with pytest.raises(ConflictError):
        services.runs.record(run.run_id, case_result())
    with pytest.raises(ConflictError):
        services.runs.transition(run.run_id, RunStatus.COMPLETED)
    services.runs.transition(run.run_id, RunStatus.RUNNING)
    services.runs.record(run.run_id, case_result())
    with pytest.raises(ConflictError):
        services.runs.record(run.run_id, case_result())
    done = services.runs.transition(run.run_id, RunStatus.COMPLETED)
    assert done.completed_at and done.completed_at.tzinfo
    assert done.config == run.config
    stored = services.runs.results(run.run_id)[0]
    assert stored.generation.text == "" and stored.scores[0].detail is None
    assert stored.generation.usage and stored.scores[0].passed is False


def test_content_is_stored_when_explicitly_enabled(settings: Settings, services: Services) -> None:
    enabled = build_services(settings.model_copy(update={"store_response_content": True}))
    run = enabled.runs.create(config())
    enabled.runs.transition(run.run_id, RunStatus.RUNNING)
    enabled.runs.record(run.run_id, case_result())
    digest = hashlib.sha256(b"private answer").hexdigest()
    expected = case_result().model_copy(update={"output_sha256": digest})
    assert enabled.runs.results(run.run_id) == [expected]
    enabled.close()


def test_unknown_references_are_rejected(services: Services) -> None:
    with pytest.raises(NotFoundError):
        services.catalog.dataset("missing")
    with pytest.raises(NotFoundError):
        services.catalog.prompt("missing")
    with pytest.raises(NotFoundError):
        services.runs.get("missing")
    with pytest.raises(NotFoundError):
        services.runs.create(config().model_copy(update={"dataset_hash": "0" * 64}))


def test_cli_upgrades_a_fresh_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "sqlite:///./nested/new.db")
    get_settings.cache_clear()
    try:
        assert main(["db", "upgrade"]) == 0
    finally:
        get_settings.cache_clear()
    assert (tmp_path / "nested" / "new.db").exists()


def test_sql_errors_do_not_repeat_values(engine: Engine) -> None:
    with pytest.raises(OperationalError) as caught, engine.connect() as connection:
        connection.execute(text("insert into missing values (:v)"), {"v": "PRIVATE-TEXT"})
    assert "PRIVATE-TEXT" not in str(caught.value)
