"""How the evaluation workflow reads a gate run. An error must never read as a verdict."""

import importlib.util
import json
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load() -> Any:
    spec = importlib.util.spec_from_file_location(
        "gate_summary", ROOT / "scripts" / "gate_summary.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


summary = load()
HOSTILE = "</details> [click](http://evil.example) `x`\n::error::injected <img src=x>"


def metrics(passed: int, failed: int, errored: int = 0) -> dict[str, Any]:
    total = passed + failed + errored
    rate = passed / (passed + failed) if passed + failed else None
    return {
        "total": total,
        "passed": passed,
        "failed": failed,
        "errored": errored,
        "pass_rate": rate,
    }


def report(
    verdict: str | None,
    *,
    classification: str = "regression_confirmed",
    codes: Sequence[str] = ("not_significant",),
    **run: Any,
) -> dict[str, Any]:
    comparison = None
    if verdict:
        comparison = {"verdict": verdict, "newly_failing": [HOSTILE, "c2"], "reasons": [HOSTILE]}
    return {
        "run": {"metrics": run.get("metrics", metrics(5, 11))},
        "baseline": {"metrics": metrics(16, 0)} if verdict else None,
        "comparison": comparison,
        "cases": [{"case_id": HOSTILE, "category": HOSTILE, "response": "SECRET-response"}],
        "explanation": {
            "classification": classification,
            "causes": [{"code": code, "label": HOSTILE} for code in codes],
        },
    }


def write(root: Path, side: str, content: Any, name: str = "a" * 32, *, html: bool = True) -> None:
    (root / side).mkdir(parents=True, exist_ok=True)
    text = content if isinstance(content, str) else json.dumps(content)
    (root / side / f"{name}.json").write_text(text, "utf-8")
    if html:  # a report is always written as a pair
        (root / side / f"{name}.html").write_text("<html></html>", "utf-8")


def both(root: Path, verdict: str | None) -> Path:
    write(root, "base", report(None, metrics=metrics(16, 0)))
    write(root, "candidate", report(verdict))
    return root


AGREE = [("pass", 0), ("improvement", 0), ("regression", 1), ("inconclusive", 2)]


@pytest.mark.parametrize(("verdict", "code"), AGREE)
def test_a_verdict_counts_when_the_exit_code_agrees(
    tmp_path: Path, verdict: str, code: int
) -> None:
    found = summary.classify(both(tmp_path, verdict), code)
    assert found.outcome == verdict.upper()
    assert found.passed is (code == 0)


@pytest.mark.parametrize(
    ("verdict", "code"),
    [(v, c) for v, expected in AGREE for c in (0, 1, 2, 3, 128) if c != expected],
)
def test_a_verdict_that_disagrees_with_the_exit_code_is_a_gate_error(
    tmp_path: Path, verdict: str, code: int
) -> None:
    found = summary.classify(both(tmp_path, verdict), code)
    assert found.outcome == "GATE ERROR" and not found.passed
    assert "disagree" in found.detail


@pytest.mark.parametrize("code", [0, 1, 2, 3, 127])
def test_no_reports_is_a_gate_error_whatever_the_code(tmp_path: Path, code: int) -> None:
    found = summary.classify(tmp_path, code)
    assert found.outcome == "GATE ERROR" and not found.passed


@pytest.mark.parametrize(
    "broken",
    ["not json", "[]", "{}", json.dumps(report(None)), json.dumps(report("new_verdict"))],
    ids=["unreadable", "not an object", "empty", "no comparison", "unknown verdict"],
)
def test_an_unusable_candidate_report_is_a_gate_error(tmp_path: Path, broken: str) -> None:
    write(tmp_path, "base", report(None))
    write(tmp_path, "candidate", broken)
    for code in (0, 1, 2):
        assert summary.classify(tmp_path, code).outcome == "GATE ERROR"


def test_two_candidate_reports_or_no_base_report_is_a_gate_error(tmp_path: Path) -> None:
    write(tmp_path / "one", "candidate", report("regression"))
    assert summary.classify(tmp_path / "one", 1).outcome == "GATE ERROR"
    two = both(tmp_path / "two", "pass")
    write(two, "candidate", report("pass"), name="b" * 32)
    assert summary.classify(two, 0).outcome == "GATE ERROR"


def test_a_base_run_with_errors_is_named(tmp_path: Path) -> None:
    write(tmp_path, "base", report(None, metrics=metrics(5, 0, 11)))
    found = summary.classify(tmp_path, 2)
    assert found.outcome == "BASELINE RUN FAILED" and not found.passed
    assert summary.classify(tmp_path, 1).outcome == "GATE ERROR"
    write(tmp_path / "clean", "base", report(None, metrics=metrics(16, 0)))
    assert summary.classify(tmp_path / "clean", 2).outcome == "GATE ERROR"


def test_no_base_prompt_is_visibly_not_evaluated(tmp_path: Path) -> None:
    (tmp_path / "no-base").write_text("", "utf-8")
    found = summary.classify(tmp_path, 0)
    assert found.outcome == "NOT EVALUATED" and found.passed and found.warn
    assert summary.classify(tmp_path, 3).outcome == "GATE ERROR"


def test_a_step_that_never_ran_is_not_a_pass(tmp_path: Path) -> None:
    found = summary.classify(both(tmp_path, "pass"), None)
    assert found.outcome == "DID NOT RUN" and not found.passed


def git(repo: Path, *arguments: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    done = subprocess.run(
        ["git", *identity, *arguments], cwd=repo, check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def changed_repo(root: Path, *paths: str) -> str:
    """A repository with one commit, then one that writes `paths`. Returns the first."""
    root.mkdir()
    git(root, "init", "-q")
    git(root, "commit", "-qm", "base", "--allow-empty")
    base = git(root, "rev-parse", "HEAD")
    for name in paths:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(name, "utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "change", "--allow-empty")
    return base


def test_changes_to_trusted_inputs_are_listed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    trusted = [
        ".github/workflows/x.yml",
        "datasets/golden/x.json",
        "scripts/x.py",
        "suites/x.json",
    ]
    others = ["prompts/gate_proof/prompt.json", "src/a.py", "datasets/README.md", "docs/scripts.md"]
    base = changed_repo(tmp_path / "repo", *trusted, *others)
    monkeypatch.chdir(tmp_path / "repo")
    assert summary.trusted_changes(base) == trusted
    assert summary.trusted_changes("HEAD") == []
    assert summary.trusted_changes("nosuchrevision") is None


def run_main(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, verdict: str | None, code: str, *paths: str
) -> tuple[int, str]:
    base = changed_repo(tmp_path / "repo", *paths)
    monkeypatch.chdir(tmp_path / "repo")
    page = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(page))
    out = both(tmp_path / "reports", verdict)
    arguments = ["--target", "gate_proof", "--report-dir", str(out), "--base", base]
    status = summary.main([*arguments, "--exit-code", code])
    return status, page.read_text("utf-8")


def test_a_regression_is_reported_with_counts_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    status, page = run_main(tmp_path, monkeypatch, "regression", "1")
    printed = capsys.readouterr().out
    assert status == 1
    assert "gate_proof: REGRESSION" in page
    assert "| baseline | 16 | 16 | 0 | 0 | 100.0% |" in page
    assert "| candidate | 16 | 5 | 11 | 0 | 31.2% |" in page
    assert "newly failing cases: 2" in page
    assert "regression_confirmed" in page and "not_significant" in page
    assert "::error title=Evaluation gate (gate_proof)::REGRESSION" in printed
    for text in (page, printed):
        assert not any(bad in text for bad in ("evil.example", "injected", "SECRET", "<img"))
    assert "trusted evaluation inputs" not in page


def test_a_pass_succeeds_and_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    status, page = run_main(tmp_path, monkeypatch, "pass", "0")
    assert status == 0 and "gate_proof: PASS" in page
    assert "::notice title=Evaluation gate (gate_proof)::PASS" in capsys.readouterr().out


def test_a_change_to_trusted_inputs_is_flagged_above_the_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    status, page = run_main(tmp_path, monkeypatch, "pass", "0", "suites/a b`c`.json")
    assert status == 0  # flagged, not failed
    assert page.index("changes trusted evaluation inputs") < page.index("gate_proof: PASS")
    assert "`suites/a?b?c?.json`" in page
    assert "::warning title=Evaluation gate (gate_proof)::" in capsys.readouterr().out


def test_an_unknown_base_says_the_check_was_not_made(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "none"))
    assert summary.trusted_changes("abc") is None
    page = summary.render("t", summary.classify(tmp_path, None), None)
    assert "could not be checked" in page


# --- the pair of files that makes a report ------------------------------------------------


@pytest.mark.parametrize("side", ["base", "candidate"])
@pytest.mark.parametrize(("verdict", "code"), [("pass", 0), ("regression", 1)])
def test_a_report_without_its_html_is_a_gate_error(
    tmp_path: Path, side: str, verdict: str, code: int
) -> None:
    root = both(tmp_path, verdict)
    (root / side / f"{'a' * 32}.html").unlink()
    found = summary.classify(root, code)
    assert found.outcome == "GATE ERROR" and not found.passed
    assert "partner" in found.detail


@pytest.mark.parametrize("side", ["base", "candidate"])
def test_an_html_without_its_json_is_a_gate_error(tmp_path: Path, side: str) -> None:
    root = both(tmp_path, "pass")
    (root / side / f"{'a' * 32}.json").unlink()
    for code in (0, 1, 2):
        assert summary.classify(root, code).outcome == "GATE ERROR"


def test_a_failed_base_run_needs_a_complete_pair_too(tmp_path: Path) -> None:
    write(tmp_path, "base", report(None, metrics=metrics(5, 0, 11)), html=False)
    assert summary.classify(tmp_path, 2).outcome == "GATE ERROR"
    write(tmp_path / "whole", "base", report(None, metrics=metrics(5, 0, 11)))
    assert summary.classify(tmp_path / "whole", 2).outcome == "BASELINE RUN FAILED"


# --- the marker that says the base had no such prompt -------------------------------------


@pytest.mark.parametrize(
    "leftovers",
    [("base",), ("candidate",), ("base", "candidate"), ("orphan",)],
    ids=["base report", "candidate report", "both reports", "stray html"],
)
def test_reports_beside_a_no_base_marker_are_a_gate_error(
    tmp_path: Path, leftovers: tuple[str, ...]
) -> None:
    (tmp_path / "no-base").write_text("", "utf-8")
    for side in leftovers:
        if side == "orphan":
            (tmp_path / "base").mkdir()
            (tmp_path / "base" / f"{'c' * 32}.html").write_text("<html></html>", "utf-8")
        else:
            write(tmp_path, side, report("pass" if side == "candidate" else None))
    found = summary.classify(tmp_path, 0)
    assert found.outcome == "GATE ERROR" and not found.passed and not found.warn
    assert "no-base" in found.detail
    assert summary.classify(tmp_path, 1).outcome == "GATE ERROR"


# --- what the workflow passes in -----------------------------------------------------------

ANNOUNCEMENT = re.compile(
    r"^::(notice|warning|error) title=Evaluation gate \([A-Za-z0-9._/?-]*\)::"
)
SAFE = "[A-Za-z0-9._/?-]*"


def gate_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    arguments: Sequence[str] = ("--exit-code", "1"),
    to_file: bool = True,
    target: str = "gate_proof",
    candidate: dict[str, Any] | None = None,
) -> tuple[int, str, str]:
    """Run the script as the workflow does. Returns its status, its page and its output."""
    base = changed_repo(tmp_path / "repo")
    monkeypatch.chdir(tmp_path / "repo")
    page = tmp_path / "summary.md"
    if to_file:
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(page))
    else:
        monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    out = both(tmp_path / "reports", "regression")
    if candidate is not None:
        write(out, "candidate", candidate)
    status = summary.main(
        ["--target", target, "--report-dir", str(out), "--base", base, *arguments]
    )
    printed = capsys.readouterr().out
    return status, page.read_text("utf-8") if to_file else printed, printed


def assert_inert(page: str, printed: str) -> None:
    """Nothing in either can be read as markup, or as a command to the runner."""
    for text in (page, printed):
        for bad in ("<img", "</details>", "](", "::error::injected", "title=pwned", "\r"):
            assert bad not in text
    commands = [line for line in printed.splitlines() if line.startswith("::")]
    assert len(commands) == 1 and ANNOUNCEMENT.match(commands[0])
    assert "::" not in commands[0].split("::", 2)[1]  # no second `::` before the message


@pytest.mark.parametrize("to_file", [True, False], ids=["summary file", "standard output"])
def test_a_classification_and_cause_codes_from_a_report_stay_inert(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    to_file: bool,
) -> None:
    hostile = report("regression", classification=HOSTILE, codes=[HOSTILE, "not_significant"])
    status, page, printed = gate_run(
        tmp_path, monkeypatch, capsys, to_file=to_file, candidate=hostile
    )
    assert status == 1 and "REGRESSION" in page
    assert re.search(rf"^- classification: `{SAFE}`$", page, re.M)
    assert re.search(rf"^- causes: `{SAFE}`, `not_significant`$", page, re.M)
    assert_inert(page, printed)


@pytest.mark.parametrize("to_file", [True, False], ids=["summary file", "standard output"])
def test_a_hostile_target_cannot_break_the_heading_or_the_annotation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    to_file: bool,
) -> None:
    target = "a::b,c=d\n::error title=pwned::injected `x` <img src=x> [l](http://e.example)"
    status, page, printed = gate_run(tmp_path, monkeypatch, capsys, to_file=to_file, target=target)
    assert status == 1
    assert re.search(rf"^## Evaluation gate {SAFE}: REGRESSION$", page, re.M)
    assert re.search(
        rf"^Full reports, when written, are in the artifact `gate-reports-{SAFE}`\.$", page, re.M
    )
    assert_inert(page, printed)


@pytest.mark.parametrize(
    "value", ["abc", "1.5", "0x1", "1e0", "--1", "1 2", "\u0661", "\u0663", "9" * 30, "1;2"]
)
def test_an_exit_code_that_is_not_a_number_is_a_gate_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    value: str,
) -> None:
    status, page, printed = gate_run(
        tmp_path, monkeypatch, capsys, arguments=(f"--exit-code={value}",)
    )
    assert status == 1 and "GATE ERROR" in page and "REGRESSION" not in page
    assert "::error title=Evaluation gate (gate_proof)::GATE ERROR" in printed
    assert "Traceback" not in printed and "Traceback" not in capsys.readouterr().err


@pytest.mark.parametrize("arguments", [(), ("--exit-code", ""), ("--exit-code", "  ")])
def test_a_missing_exit_code_means_the_step_did_not_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    arguments: tuple[str, ...],
) -> None:
    status, page, _ = gate_run(tmp_path, monkeypatch, capsys, arguments=arguments)
    assert status == 1 and "DID NOT RUN" in page and "REGRESSION" not in page


@pytest.mark.parametrize("value", ["0", "1", "2", "3", "-1", "127", "255"])
def test_a_plain_number_is_still_accepted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    value: str,
) -> None:
    _, page, _ = gate_run(tmp_path, monkeypatch, capsys, arguments=("--exit-code", value))
    assert ("REGRESSION" in page) is (value == "1")
