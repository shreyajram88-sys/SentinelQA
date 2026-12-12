"""End to end: the real demo inputs, a real database, the mock provider, no network."""

from pathlib import Path

import pytest

from sentinelqa.cli.commands import main
from sentinelqa.core.config import Settings, get_settings
from sentinelqa.domain.runs import Verdict
from sentinelqa.workflows import run_demo

ROOT = Path(__file__).resolve().parents[2]
DATASET = ROOT / "datasets" / "golden" / "customer_support.json"
SUITE = ROOT / "suites" / "customer_support.json"
PROMPTS = ROOT / "prompts" / "customer_classifier"


@pytest.fixture(autouse=True)
def fresh_settings() -> None:
    get_settings.cache_clear()


def test_demo_detects_the_degraded_prompt_reproducibly(settings: Settings, tmp_path: Path) -> None:
    outcomes = []
    for _ in range(2):
        result = run_demo(ROOT, settings, tmp_path / "reports")
        unchanged, degraded = result.steps
        assert result.as_expected
        assert result.baseline.config.model == "mock-keyword-classifier-1"
        assert unchanged.comparison.verdict is Verdict.PASS
        assert unchanged.metrics.pass_rate == 1.0
        assert degraded.comparison.verdict is Verdict.REGRESSION
        assert degraded.metrics.evaluator_pass_rates["label_exact"] == 5 / 16
        assert degraded.report.exists()
        outcomes.append((degraded.metrics, degraded.comparison.newly_failing))
    assert outcomes[0] == outcomes[1]


def test_demo_ignores_a_groq_provider_setting(settings: Settings, tmp_path: Path) -> None:
    configured = settings.model_copy(update={"provider": "groq"})
    assert run_demo(ROOT, configured, tmp_path).as_expected


def test_demo_command(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    assert main(["demo", "--root", str(ROOT), "--report-dir", str(tmp_path / "r")]) == 0
    assert "REGRESSION" in capsys.readouterr().out


def cli(prompt: str, *extra: str) -> int:
    return main(
        [
            "run",
            "--dataset", str(DATASET),
            "--suite", str(SUITE),
            "--prompt", str(PROMPTS / prompt),
            *extra,
        ]
    )  # fmt: skip


def test_cli_workflow_and_exit_codes(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli("baseline.json", "--set-baseline", "main") == 0
    assert cli("baseline.json", "--baseline", "main") == 0
    assert cli("degraded.json", "--baseline", "main") == 1
    output = capsys.readouterr().out
    run_id = output.rsplit("\nrun ", 1)[1].split()[0]
    assert main(["compare", "--run", run_id, "--baseline", "main"]) == 1

    # A regressing run must not overwrite the baseline, even with --replace.
    assert cli("degraded.json", "--baseline", "main", "--set-baseline", "main", "--replace") == 1
    assert "baseline not saved" in capsys.readouterr().out
    assert cli("baseline.json", "--baseline", "main") == 0

    assert cli("baseline.json", "--set-baseline", "main") == 3
    assert cli("baseline.json", "--baseline", "missing") == 3
    assert main(["compare", "--run", "missing", "--baseline", "main"]) == 3
    assert "error:" in capsys.readouterr().err


def test_usage_errors_do_not_look_like_verdicts() -> None:
    with pytest.raises(SystemExit) as stopped:
        main(["run"])
    assert stopped.value.code == 3


def test_crashes_do_not_look_like_regressions(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    (tmp_path / "junk.db").write_bytes(b"not a database" * 100)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'junk.db'}")
    assert main(["db", "upgrade"]) == 3
    assert "unexpected failure" in capsys.readouterr().err

    get_settings.cache_clear()
    monkeypatch.setenv("MAX_RETRIES", "SECRETVALUE")
    assert main(["db", "upgrade"]) == 3
    message = capsys.readouterr().err
    assert "max_retries" in message and "SECRETVALUE" not in message
