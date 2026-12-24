"""`replay` runs a stored evaluation again from the database, not from today's files."""

import json
import re
from pathlib import Path
from typing import Any

import pytest

from sentinelqa.cli.commands import main
from sentinelqa.core.config import get_settings
from sentinelqa.domain.generation import GenerationRequest, GenerationResult
from sentinelqa.domain.runs import RunConfig
from sentinelqa.providers.mock_provider import MockProvider
from sentinelqa.services.runs import RunService

SUITE = "evals/suite.json"
INPUTS = ["--dataset", "evals/dataset.json", "--prompt", "evals/prompt.json", "--suite", SUITE]


@pytest.fixture
def run_id(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> str:
    get_settings.cache_clear()
    assert main(["init"]) == 0
    capsys.readouterr()
    assert main(["run", *INPUTS]) == 0
    found = re.match(r"run ([0-9a-f]{32}) ", capsys.readouterr().out)
    assert found
    return found.group(1)


def edit(path: str, change: Any) -> None:
    document = json.loads(Path(path).read_text("utf-8"))
    change(document)
    Path(path).write_text(json.dumps(document), "utf-8")


def replay(run_id: str, *extra: str) -> int:
    return main(["replay", "--run", run_id, "--suite", SUITE, *extra])


def test_replay_uses_the_stored_inputs_and_not_the_files(
    run_id: str, capsys: pytest.CaptureFixture[str]
) -> None:
    Path("evals/dataset.json").unlink()
    Path("evals/prompt.json").unlink()
    assert replay(run_id) == 0
    output = capsys.readouterr().out
    assert "same answer in 16 of 16 cases" in output and "PASS" in output
    assert len(list(Path("reports").glob("*.html"))) == 2


def test_replay_reports_a_model_that_answers_differently(
    run_id: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def changed(self: MockProvider, request: GenerationRequest) -> GenerationResult:
        model = self.resolve_model(request)
        return GenerationResult(provider="mock", requested_model=model, model=model, text="other")

    monkeypatch.setattr(MockProvider, "generate", changed)
    assert replay(run_id) == 1
    assert "same answer in 2 of 16 cases" in capsys.readouterr().out


def test_replay_keeps_the_recorded_policy(run_id: str, monkeypatch: pytest.MonkeyPatch) -> None:
    edit(SUITE, lambda suite: suite["policy"].update(max_pass_rate_drop=1.0, max_metric_drop=1.0))
    monkeypatch.setattr(
        MockProvider,
        "generate",
        lambda self, request: GenerationResult(
            provider="mock", requested_model=self.resolve_model(request), text="other"
        ),
    )
    assert replay(run_id) == 1


def test_replay_refuses_changed_evaluators(run_id: str, capsys: pytest.CaptureFixture[str]) -> None:
    edit(SUITE, lambda suite: suite["evaluators"].pop())
    assert replay(run_id) == 3
    assert "evaluators" in capsys.readouterr().err


def test_an_unknown_run_is_an_error(run_id: str) -> None:
    assert replay("0" * 32) == 3


def test_a_hosted_run_is_not_repeated_without_saying_so(
    run_id: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    original = RunService.get

    def hosted(self: RunService, wanted: str) -> Any:
        run = original(self, wanted)
        config = RunConfig.model_validate({**run.config.model_dump(), "provider": "groq"})
        return run.model_copy(update={"config": config})

    monkeypatch.setattr(RunService, "get", hosted)
    assert replay(run_id) == 3
    assert "--provider groq" in capsys.readouterr().err


def test_a_different_provider_is_refused(run_id: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert replay(run_id, "--provider", "ollama") == 3
    assert "mock" in capsys.readouterr().err


def test_personal_data_stored_earlier_is_not_sent_once_redaction_is_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    get_settings.cache_clear()
    assert main(["init"]) == 0
    edit(
        "evals/dataset.json",
        lambda d: d["cases"][0]["inputs"].update(message="I was charged twice, jo@example.com"),
    )
    capsys.readouterr()
    assert main(["run", *INPUTS]) == 0
    stored = capsys.readouterr().out.split()[1]
    monkeypatch.setenv("REDACT_PII", "true")
    get_settings.cache_clear()
    assert replay(stored) == 3
    assert "REDACT_PII" in capsys.readouterr().err
