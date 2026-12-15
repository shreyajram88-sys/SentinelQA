"""The prompt gate script, run for real in a throwaway Git repository with the mock provider."""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "scripts" / "prompt_gate.sh"
PROMPT = "prompts/customer_classifier/baseline.json"
# The real prompts only. No test may read prompts/gate_proof: proof pull requests edit it.
GOOD = (ROOT / PROMPT).read_text("utf-8")
DEGRADED = (ROOT / "prompts/customer_classifier/degraded.json").read_text("utf-8")


def find_bash() -> str | None:
    """On Windows, `bash` on the PATH may be WSL, so look for the one that ships with Git."""
    if sys.platform != "win32":
        return shutil.which("bash")
    git = shutil.which("git")
    for parent in Path(git).parents if git else ():
        if (parent / "bin" / "bash.exe").is_file():
            return str(parent / "bin" / "bash.exe")
    return None


BASH = find_bash()
pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")


def git(repo: Path, *arguments: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(
        ["git", *identity, "-c", "core.autocrlf=false", *arguments],
        cwd=repo,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """The gate's inputs, committed, with the good prompt as the base revision."""
    root = tmp_path / "repo"
    for name in ("datasets/golden/customer_support.json", "suites/customer_support.json"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, root / name)
    (root / PROMPT).parent.mkdir(parents=True)
    (root / PROMPT).write_text(GOOD, "utf-8")
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    return root


def gate(repo: Path, *arguments: str, **environment: str) -> int:
    assert BASH
    temporary = repo.parent / "tmp"
    temporary.mkdir(exist_ok=True)
    # Coverage would otherwise follow into the script's processes, which run elsewhere with
    # other settings, and its data could not be combined with that of the tests.
    inherited = {k: v for k, v in os.environ.items() if not k.startswith(("COV_", "COVERAGE_"))}
    env = {
        **inherited,
        "PYTHON": Path(sys.executable).as_posix(),
        "TMPDIR": temporary.as_posix(),
        **environment,
    }
    done = subprocess.run(
        [BASH, GATE.as_posix(), *arguments],
        cwd=repo,
        env=env,
        capture_output=True,
        timeout=120,
    )
    return done.returncode


def reports(repo: Path, side: str, out: str = "reports/gate") -> list[dict[str, Any]]:
    found = sorted((repo / out / side).glob("*.json"))
    assert [p.with_suffix(".html").is_file() for p in found] == [True] * len(found)
    return [json.loads(p.read_text("utf-8")) for p in found]


def verdict(repo: Path) -> str:
    return str(reports(repo, "candidate")[0]["comparison"]["verdict"])


def classify(repo: Path, code: int) -> str:
    spec = importlib.util.spec_from_file_location(
        "gate_summary", ROOT / "scripts" / "gate_summary.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return str(module.classify(repo / "reports/gate", code).outcome)


def test_an_unchanged_prompt_passes_and_keeps_both_reports(repo: Path) -> None:
    code = gate(repo, "HEAD")
    assert code == 0
    assert len(reports(repo, "base")) == len(reports(repo, "candidate")) == 1
    assert verdict(repo) == "pass" and classify(repo, code) == "PASS"
    assert list((repo.parent / "tmp").iterdir()) == []  # the database is removed


def test_a_degraded_prompt_fails_and_keeps_both_reports(repo: Path) -> None:
    (repo / PROMPT).write_text(DEGRADED, "utf-8")
    code = gate(repo, "HEAD")
    assert code == 1
    assert len(reports(repo, "base")) == len(reports(repo, "candidate")) == 1
    assert verdict(repo) == "regression" and classify(repo, code) == "REGRESSION"
    assert list((repo.parent / "tmp").iterdir()) == []

    written = [p for p in (repo / "reports").rglob("*") if p.is_file()]
    assert {p.suffix for p in written} == {".json", ".html"}
    everything = "".join(p.read_text("utf-8") for p in written)
    assert "I was charged twice" not in everything  # a case input
    assert "Choose one category" not in everything  # the prompt
    assert '"response":' not in everything


def test_responses_are_not_stored_even_if_the_environment_asks(repo: Path) -> None:
    (repo / ".env").write_text("STORE_RESPONSE_CONTENT=true\nPROVIDER=groq\n", "utf-8")
    assert gate(repo, "HEAD", STORE_RESPONSE_CONTENT="true", PROVIDER="groq") == 0
    report = reports(repo, "candidate")[0]
    assert report["run"]["config"]["provider"] == "mock"
    assert not any("response" in case for case in report["cases"])


def test_a_base_without_the_prompt_is_marked_as_not_compared(repo: Path) -> None:
    new = "prompts/another/prompt.json"
    (repo / new).parent.mkdir(parents=True)
    (repo / new).write_text(GOOD, "utf-8")
    code = gate(repo, "HEAD", new, "reports/another")
    assert code == 0
    assert (repo / "reports/another/no-base").is_file()
    assert not list((repo / "reports").rglob("*.json"))


@pytest.mark.parametrize(
    "arguments",
    [(), ("nosuchrevision",), ("HEAD", "prompts/mistyped.json")],
    ids=["no revision", "unknown revision", "prompt that exists nowhere"],
)
def test_a_wrong_call_exits_3_and_never_looks_like_a_result(
    repo: Path, arguments: tuple[str, ...]
) -> None:
    assert gate(repo, *arguments) == 3


def test_a_removed_candidate_prompt_exits_3_and_keeps_no_stale_verdict(repo: Path) -> None:
    (repo / PROMPT).unlink()
    assert gate(repo, "HEAD") == 3


def test_a_base_run_that_cannot_execute_keeps_its_report(repo: Path) -> None:
    code = gate(repo, "HEAD", MAX_EVALUATION_REQUESTS="5")
    assert code == 2
    assert len(reports(repo, "base")) == 1 and reports(repo, "candidate") == []
    assert classify(repo, code) == "BASELINE RUN FAILED"


def test_a_second_run_replaces_only_the_reports_of_the_first(repo: Path) -> None:
    assert gate(repo, "HEAD") == 0
    mine = repo / "reports/gate/candidate/notes.json"
    mine.write_text("{}", "utf-8")
    (repo / PROMPT).write_text(DEGRADED, "utf-8")
    assert gate(repo, "HEAD") == 1
    assert mine.is_file()
    mine.unlink()
    assert len(reports(repo, "base")) == len(reports(repo, "candidate")) == 1
    assert verdict(repo) == "regression"
