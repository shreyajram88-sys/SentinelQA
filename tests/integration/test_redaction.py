"""With REDACT_PII on, personal data reaches neither the provider nor the database."""

import json
from pathlib import Path
from typing import Any

import pytest

from sentinelqa.cli.commands import main
from sentinelqa.core.config import get_settings
from sentinelqa.domain.generation import GenerationRequest, GenerationResult
from sentinelqa.providers.mock_provider import MockProvider

INPUTS = ["--dataset", "evals/dataset.json", "--prompt", "evals/prompt.json"]
INPUTS += ["--suite", "evals/suite.json"]
EMAIL, PHONE = "jo@example.com", "9876543210"


@pytest.fixture
def seen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Personal data in the inputs, and a model that repeats what it is told."""
    get_settings.cache_clear()
    assert main(["init"]) == 0
    dataset = tmp_path / "evals" / "dataset.json"
    document: dict[str, Any] = json.loads(dataset.read_text("utf-8"))
    document["cases"][0]["inputs"]["message"] = f"I was charged twice, write to {EMAIL}"
    document["cases"][0]["metadata"] = {"from": [EMAIL]}
    dataset.write_text(json.dumps(document), "utf-8")
    prompt = tmp_path / "evals" / "prompt.json"
    system = prompt.read_text("utf-8").replace("You classify", f"Ask {PHONE}. You classify")
    prompt.write_text(system, "utf-8")
    sent: list[str] = []

    def echo(self: MockProvider, request: GenerationRequest) -> GenerationResult:
        sent.append(" ".join(message.content for message in request.messages))
        text = f"billing for {EMAIL}"
        return GenerationResult(provider="mock", requested_model="m", model="m", text=text)

    monkeypatch.setattr(MockProvider, "generate", echo)
    monkeypatch.setenv("STORE_RESPONSE_CONTENT", "true")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///./pii.db")
    return sent


def test_nothing_personal_is_sent_or_stored(
    seen: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REDACT_PII", "true")
    assert main(["run", *INPUTS]) == 0
    assert any("[EMAIL]" in text for text in seen) and "[PHONE]" in seen[0]
    kept = [tmp_path / "pii.db", *(tmp_path / "reports").iterdir()]
    for value in [*(text.encode() for text in seen), *(path.read_bytes() for path in kept)]:
        assert EMAIL.encode() not in value and PHONE.encode() not in value


def test_without_it_the_run_warns_with_counts_only(
    seen: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["run", *INPUTS]) == 0
    error = capsys.readouterr().err
    assert "REDACT_PII" in error and "email 2" in error and "phone 1" in error
    assert EMAIL not in error and PHONE not in error
    assert any(EMAIL in text for text in seen)  # inputs are not altered silently


def test_the_bundled_example_does_not_warn(capsys: pytest.CaptureFixture[str]) -> None:
    get_settings.cache_clear()
    assert main(["init"]) == 0
    assert main(["run", *INPUTS]) == 0
    assert "REDACT_PII" not in capsys.readouterr().err
