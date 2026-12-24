"""Compare a prompt file with the same file at a Git revision, using a throwaway database.

Both runs use the current dataset and suite. Reports go to `<report-dir>/base` and `/candidate`
whether or not the gate passes; the database, which holds prompt and dataset text, is deleted.
"""

import os
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from sentinelqa.core.config import Settings
from sentinelqa.core.exceptions import GateError
from sentinelqa.domain.evaluation import Comparison, RunMetrics
from sentinelqa.domain.runs import CaseResult, RunRecord
from sentinelqa.workflows import evaluate, open_services, write_reports

NO_BASE = "no-base"  # marks a report directory where there was nothing to compare
_BASELINE = "base"
_REPORT = re.compile(r"[0-9a-f]{32}\.(json|html)")


@dataclass(frozen=True)
class GateRun:
    run: RunRecord
    results: tuple[CaseResult, ...]
    report: Path

    @property
    def metrics(self) -> RunMetrics:
        return RunMetrics.model_validate(self.run.metrics)


@dataclass(frozen=True)
class GateResult:
    """`base` is None if the revision has no such prompt; `candidate` if the base run failed."""

    base: GateRun | None = None
    candidate: GateRun | None = None
    comparison: Comparison | None = None


def run_gate(
    settings: Settings,
    *,
    base_ref: str,
    dataset: Path,
    prompt: Path,
    suite: Path,
    report_directory: Path,
    provider: str | None = None,
    warn: Callable[[str], None] = lambda _: None,
) -> GateResult:
    _remove_earlier(report_directory)
    revision = _resolve(base_ref)
    if not prompt.is_file():
        raise GateError(f"no such prompt: {prompt}")
    previous = _content_at(revision, prompt)
    if previous is None:
        report_directory.mkdir(parents=True, exist_ok=True)
        (report_directory / NO_BASE).touch()
        return GateResult()

    with TemporaryDirectory(prefix="sentinelqa-gate-") as folder:
        base_prompt = Path(folder) / "base.json"
        base_prompt.write_bytes(previous)
        database = f"sqlite:///{(Path(folder) / 'gate.db').as_posix()}"
        services = open_services(settings.model_copy(update={"database_url": database}))
        try:

            def run(path: Path) -> RunRecord:
                return evaluate(
                    services,
                    settings,
                    dataset=dataset,
                    prompt=path,
                    suite=suite,
                    provider=provider,
                    warn=warn,
                )

            def finish(record: RunRecord, side: str, comparison: Comparison | None) -> GateRun:
                _, html = write_reports(
                    services, record.run_id, report_directory / side, comparison
                )
                return GateRun(record, tuple(services.runs.results(record.run_id)), html)

            base = finish(run(base_prompt), "base", None)
            if base.metrics.errored:
                return GateResult(base=base)
            services.evaluation.set_baseline(_BASELINE, base.run.run_id)
            record = run(prompt)
            comparison = services.evaluation.compare(record.run_id, _BASELINE)
            return GateResult(base, finish(record, "candidate", comparison), comparison)
        finally:
            services.close()


def render_summary(result: GateResult, exit_code: int) -> str:
    """Markdown for a CI job page. Counts only: names and text come from whoever made the change."""
    if result.base is None:
        verdict = "NOT COMPARED"
    elif result.comparison is None:
        verdict = "BASE RUN FAILED"
    else:
        verdict = result.comparison.verdict.value.upper()
    lines = [f"## SentinelQA gate: {verdict}", "", f"Exit code {exit_code}.", ""]
    if result.base is None:
        lines += ["The base revision does not have this prompt, so nothing was compared.", ""]
    else:
        lines += [
            "| run | cases | passed | failed | errored | pass rate |",
            "|---|---|---|---|---|---|",
        ]
        for name, side in (("base", result.base), ("candidate", result.candidate)):
            if side:
                m = side.metrics
                rate = "n/a" if m.pass_rate is None else f"{m.pass_rate:.1%}"
                lines.append(
                    f"| {name} | {m.total} | {m.passed} | {m.failed} | {m.errored} | {rate} |"
                )
        lines.append("")
    if result.comparison:
        lines += [f"Newly failing cases: {len(result.comparison.newly_failing)}", ""]
    return "\n".join(lines)


def _remove_earlier(directory: Path) -> None:
    """Remove what an earlier gate wrote here, and nothing else, so it cannot pass for this one."""
    (directory / NO_BASE).unlink(missing_ok=True)
    for side in ("base", "candidate"):
        for path in (directory / side).glob("*"):
            if _REPORT.fullmatch(path.name):
                path.unlink()


def _git(*arguments: str) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(["git", *arguments], capture_output=True, check=False, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        raise GateError(f"git could not be run ({type(exc).__name__})") from exc


def _resolve(base_ref: str) -> str:
    done = _git("rev-parse", "--verify", "--quiet", "--end-of-options", f"{base_ref}^{{commit}}")
    if done.returncode != 0:
        raise GateError(f"unknown base revision: {base_ref!r} (is this a Git repository?)")
    return done.stdout.decode("ascii").strip()


def _content_at(revision: str, path: Path) -> bytes | None:
    # A leading ./ makes Git read the path relative to the current directory.
    name = f"{revision}:./{Path(os.path.relpath(path)).as_posix()}"
    if _git("cat-file", "-e", name).returncode != 0:
        return None
    done = _git("cat-file", "blob", name)
    if done.returncode != 0:
        raise GateError(f"{path} could not be read from the base revision")
    return done.stdout
