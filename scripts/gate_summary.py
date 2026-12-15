"""Say what a prompt gate run showed, from its exit code and its reports together.

An exit code alone is ambiguous (a failure while Python imports the package can also exit 1), so
a verdict counts only when the candidate report holds the verdict that matches the code. Only
verdicts, codes and counts are written out: case names, reasons and model text are chosen by
whoever opened the pull request, and do not belong on the page.

Standard library only, so that it still runs when installing the project failed.
"""

import argparse
import json
import os
import re
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# The exit code of the CLI for each verdict.
EXIT_CODES = {"pass": 0, "improvement": 0, "regression": 1, "inconclusive": 2}
# Changes to these alter what the gate checks, or how, on both sides of the comparison.
TRUSTED = ("suites/", "datasets/golden/", "scripts/", ".github/workflows/")
_EXIT_CODE = re.compile(r"-?[0-9]{1,4}")  # ASCII digits only


@dataclass(frozen=True)
class Outcome:
    outcome: str
    detail: str
    passed: bool = False
    warn: bool = False
    candidate: dict[str, Any] | None = None  # its report, only when it holds a verdict


def _reports(folder: Path) -> list[dict[str, Any] | None]:
    """Every report in a folder; None for one that cannot be read."""
    found: list[dict[str, Any] | None] = []
    for path in sorted(folder.glob("*.json")):
        try:
            content = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError, RecursionError):
            content = None
        found.append(content if isinstance(content, dict) else None)
    return found


def _part(value: Any, key: str) -> Any:
    return value.get(key) if isinstance(value, dict) else None


def _error(detail: str) -> Outcome:
    return Outcome("GATE ERROR", detail)


def _unpaired(folder: Path) -> bool:
    """True if a JSON report lacks its HTML twin, or the other way round. They come as a pair."""
    return {p.stem for p in folder.glob("*.json")} != {p.stem for p in folder.glob("*.html")}


def classify(report_dir: Path, exit_code: int | None) -> Outcome:
    if exit_code is None:
        return Outcome("DID NOT RUN", "An earlier step failed, so nothing was evaluated.")
    base_dir, candidate_dir = report_dir / "base", report_dir / "candidate"
    if (report_dir / "no-base").is_file():
        # The marker says that nothing was run, so anything left behind contradicts it.
        if any(folder.is_dir() and any(folder.iterdir()) for folder in (base_dir, candidate_dir)):
            return _error("Reports exist beside the no-base marker: what was compared is unclear.")
        if exit_code != 0:
            return _error(f"There was nothing to compare, yet the gate exited {exit_code}.")
        detail = "The base revision has no such prompt, so nothing was compared."
        return Outcome("NOT EVALUATED", detail, passed=True, warn=True)
    if _unpaired(base_dir) or _unpaired(candidate_dir):
        return _error("A report is missing its JSON or HTML partner.")

    base, candidate = _reports(base_dir), _reports(candidate_dir)
    if not candidate:
        errored = _part(_part(_part(base[0], "run"), "metrics"), "errored") if base else None
        if exit_code == 2 and errored:
            detail = "Cases of the base prompt did not execute, so nothing was compared."
            return Outcome("BASELINE RUN FAILED", detail)
        return _error(f"No candidate report was written (exit code {exit_code}).")
    if len(candidate) != 1 or len(base) != 1 or base[0] is None:
        return _error("Expected exactly one readable report each for base and candidate.")

    verdict = _part(_part(candidate[0], "comparison"), "verdict")
    if not isinstance(verdict, str) or verdict not in EXIT_CODES:
        return _error(f"The candidate report holds no known verdict (exit code {exit_code}).")
    if EXIT_CODES[verdict] != exit_code:
        return _error(f"The report says {verdict} but the gate exited {exit_code}: they disagree.")
    return Outcome(
        verdict.upper(),
        f"Exit code {exit_code}, matching the report.",
        passed=exit_code == 0,
        candidate=candidate[0],
    )


def trusted_changes(base: str) -> list[str] | None:
    """Trusted inputs that differ from `base`; None if that cannot be established."""
    command = ["git", "diff", "--name-only", "--no-renames", "-z", f"{base}...HEAD", "--"]
    try:
        done = subprocess.run(command, capture_output=True, check=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    names = done.stdout.decode("utf-8", errors="replace").split("\0")
    return [name for name in names if name.startswith(TRUSTED)]


def _safe(value: object) -> str:
    """Text that cannot form Markdown, HTML or a workflow command (no colon: `::` ends one)."""
    return re.sub(r"[^A-Za-z0-9._/-]", "?", str(value))[:120]


def _count(value: object) -> str:
    return str(value) if type(value) is int else "unknown"


def _counts(name: str, metrics: Any) -> str:
    rate = _part(metrics, "pass_rate")
    cells = [_count(_part(metrics, key)) for key in ("total", "passed", "failed", "errored")]
    cells.append(f"{rate:.1%}" if isinstance(rate, int | float) else "unknown")
    return f"| {name} | {' | '.join(cells)} |"


def _details(report: dict[str, Any]) -> list[str]:
    explanation = _part(report, "explanation")
    causes = _part(explanation, "causes")
    codes = [_safe(_part(cause, "code")) for cause in causes or []]
    failing = _part(_part(report, "comparison"), "newly_failing")
    return [
        "| run | cases | passed | failed | errored | pass rate |",
        "|---|---|---|---|---|---|",
        _counts("baseline", _part(_part(report, "baseline"), "metrics")),
        _counts("candidate", _part(_part(report, "run"), "metrics")),
        "",
        f"- classification: `{_safe(_part(explanation, 'classification') or 'unknown')}`",
        f"- causes: {', '.join(f'`{code}`' for code in codes) or 'none'}",
        f"- newly failing cases: {len(failing) if isinstance(failing, list) else 'unknown'}",
    ]


def render(target: str, outcome: Outcome, changed: list[str] | None) -> str:
    lines: list[str] = []
    if changed is None:
        lines += ["> **Warning:** changes to trusted evaluation inputs could not be checked.", ""]
    elif changed:
        lines += [
            "> **Warning: this pull request changes trusted evaluation inputs.** Both runs use",
            "> its own copies, so the comparison cannot show what these changes do. Review them.",
            "",
            *(f"- `{_safe(name)}`" for name in changed),
            "",
        ]
    lines += [f"## Evaluation gate {_safe(target)}: {outcome.outcome}", "", outcome.detail, ""]
    if outcome.candidate:
        lines += [*_details(outcome.candidate), ""]
    lines += [f"Full reports, when written, are in the artifact `gate-reports-{_safe(target)}`."]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", required=True)
    parser.add_argument("--report-dir", type=Path, required=True)
    parser.add_argument("--exit-code", default="", help="empty if the gate step did not run")
    parser.add_argument("--base", required=True, help="revision the pull request starts from")
    arguments = parser.parse_args(argv)

    text = arguments.exit_code.strip()
    if text and not _EXIT_CODE.fullmatch(text):
        outcome = _error("The exit code of the gate step is not a number.")
    else:
        outcome = classify(arguments.report_dir, int(text) if text else None)
    changed = trusted_changes(arguments.base)
    page = render(arguments.target, outcome, changed)
    destination = os.environ.get("GITHUB_STEP_SUMMARY")
    if destination:
        with open(destination, "a", encoding="utf-8") as handle:
            handle.write(page)
    else:
        print(page)

    title = f"title=Evaluation gate ({_safe(arguments.target)})"
    level = "warning" if outcome.warn else "notice" if outcome.passed else "error"
    print(f"::{level} {title}::{outcome.outcome}: {outcome.detail}")
    if changed or changed is None:
        what = "changed" if changed else "could not be checked"
        print(f"::warning {title}::trusted evaluation inputs {what}")
    return 0 if outcome.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
