"""`init`, the packaged demo and `gate`, through the command line with the mock provider."""

import json
import subprocess
from pathlib import Path

import pytest

from sentinelqa.cli.commands import main
from sentinelqa.core.config import get_settings
from sentinelqa.workflows import EXAMPLES

FILES = ("evals/dataset.json", "evals/prompt.json", "evals/suite.json")
INPUTS = ["--dataset", FILES[0], "--prompt", FILES[1], "--suite", FILES[2]]


@pytest.fixture(autouse=True)
def fresh_settings() -> None:
    get_settings.cache_clear()


def git(*arguments: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(
        ["git", *identity, "-c", "core.autocrlf=false", *arguments], check=True, capture_output=True
    )


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A new repository, unrelated to this one, with the starter files committed."""
    root = tmp_path / "project"
    root.mkdir()
    monkeypatch.chdir(root)
    assert main(["init"]) == 0
    git("init", "-q")
    git("add", "-A")
    git("commit", "-qm", "base")
    return root


def degrade(project: Path) -> None:
    (project / FILES[1]).write_text((EXAMPLES / "degraded_prompt.json").read_text("utf-8"), "utf-8")


def gate(*extra: str) -> int:
    return main(["gate", "--base-ref", "HEAD", *INPUTS, *extra])


# --- init -------------------------------------------------------------------


def test_init_creates_files_that_run_as_they_are(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["init"]) == 0
    output = capsys.readouterr().out
    assert all((tmp_path / name).is_file() for name in FILES)
    assert "run --dataset evals/dataset.json" in output  # the next step is spelled out
    assert main(["run", *INPUTS, "--set-baseline", "main"]) == 0


def test_init_accepts_a_folder_that_does_not_exist_yet(tmp_path: Path) -> None:
    assert main(["init", "new/place"]) == 0
    assert (tmp_path / "new" / "place" / FILES[0]).is_file()


def test_init_never_overwrites_and_writes_nothing_if_one_file_exists(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mine = tmp_path / FILES[1]
    mine.parent.mkdir()
    mine.write_text("mine", "utf-8")
    assert main(["init"]) == 3
    assert "already exists" in capsys.readouterr().err
    assert mine.read_text("utf-8") == "mine"
    assert not (tmp_path / FILES[0]).exists() and not (tmp_path / FILES[2]).exists()


# --- demo -------------------------------------------------------------------


def test_the_demo_needs_no_checkout(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["demo"]) == 0  # the current directory is empty
    assert "Demo succeeded" in capsys.readouterr().out
    assert len(list((tmp_path / "reports" / "demo").glob("*.html"))) == 2


# --- gate -------------------------------------------------------------------


def test_gate_passes_an_unchanged_prompt_and_leaves_no_database(project: Path) -> None:
    assert gate() == 0
    assert len(list((project / "reports/gate/base").glob("*.json"))) == 1
    assert len(list((project / "reports/gate/candidate").glob("*.json"))) == 1
    assert not (project / "data").exists()


def test_gate_fails_a_degraded_prompt_and_summarises_it(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    degrade(project)
    summary = project / "summary.md"
    summary.write_text("earlier step\n", "utf-8")
    assert gate("--summary", str(summary)) == 1
    assert "REGRESSION" in capsys.readouterr().out
    text = summary.read_text("utf-8")
    assert text.startswith("earlier step\n") and "REGRESSION" in text
    assert "| base | 16 | 16 | 0 | 0 | 100.0% |" in text
    assert "billing-001" not in text  # counts only: names come from whoever wrote the change


def test_gate_works_from_a_subfolder(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    degrade(project)
    monkeypatch.chdir(project / "evals")
    inputs = ["--dataset", "dataset.json", "--prompt", "prompt.json", "--suite", "suite.json"]
    assert main(["gate", "--base-ref", "HEAD", *inputs]) == 1


def test_gate_does_not_compare_a_prompt_that_the_base_lacks(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    new = project / "evals" / "new.json"
    new.write_text((project / FILES[1]).read_text("utf-8"), "utf-8")
    summary = project / "summary.md"
    inputs = ["--dataset", FILES[0], "--prompt", "evals/new.json", "--suite", FILES[2]]
    assert main(["gate", "--base-ref", "HEAD", *inputs, "--summary", str(summary)]) == 0
    assert "nothing to compare" in capsys.readouterr().out
    assert "NOT COMPARED" in summary.read_text("utf-8")
    assert (project / "reports/gate/no-base").is_file()


@pytest.mark.parametrize("revision", ["nosuchrevision", "--help", ""])
def test_gate_rejects_a_bad_revision(
    project: Path, revision: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["gate", f"--base-ref={revision}", *INPUTS]) == 3
    assert "unknown base revision" in capsys.readouterr().err


def test_gate_outside_a_repository_is_an_error_and_not_a_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    assert main(["init"]) == 0
    assert gate() == 3
    assert "error:" in capsys.readouterr().err


def test_gate_without_git_says_so(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PATH", "")
    assert gate() == 3
    assert "git" in capsys.readouterr().err


def test_gate_reports_a_base_run_that_could_not_execute(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MAX_EVALUATION_REQUESTS", "5")
    assert gate() == 2
    assert "MAX_EVALUATION_REQUESTS=5" in capsys.readouterr().out
    assert len(list((project / "reports/gate/base").glob("*.json"))) == 1
    assert not (project / "reports/gate/candidate").exists()


def test_gate_replaces_only_its_own_reports(project: Path) -> None:
    assert gate() == 0
    mine = project / "reports/gate/candidate/notes.json"
    mine.write_text("{}", "utf-8")
    degrade(project)
    assert gate() == 1
    assert mine.is_file()
    (report,) = [p for p in mine.parent.glob("*.json") if p != mine]
    assert json.loads(report.read_text("utf-8"))["comparison"]["verdict"] == "regression"
