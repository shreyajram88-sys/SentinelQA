"""Honest latency, budget messages, stopping after a failure, and safe report writing."""

import json
import os
import re
import shutil
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import wait as concurrent_wait
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from sentinelqa.cli.commands import main
from sentinelqa.core.config import Settings, get_settings
from sentinelqa.core.exceptions import ReportError, ReportRecoveryError
from sentinelqa.domain.datasets import DatasetVersion, TestCase
from sentinelqa.domain.evaluation import EvaluationSuite, EvaluatorSpec
from sentinelqa.domain.generation import (
    GenerationRequest,
    GenerationResult,
    ProviderErrorInfo,
    ProviderErrorKind,
)
from sentinelqa.domain.prompts import PromptVersion
from sentinelqa.domain.runs import CaseResult, RunStatus
from sentinelqa.engine import runner
from sentinelqa.engine.evaluator import build_evaluators
from sentinelqa.engine.runner import execute
from sentinelqa.engine.scoring import compute_metrics
from sentinelqa.providers.resilient import ResilientProvider
from sentinelqa.reporting import files as report_files
from sentinelqa.reporting.files import write_atomically
from sentinelqa.workflows import open_services

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = json.loads((ROOT / "datasets/golden/customer_support.json").read_text("utf-8"))
SUITE = ROOT / "suites/customer_support.json"
PROMPT_FILE = ROOT / "prompts/customer_classifier/baseline.json"
DEGRADED = ROOT / "prompts/customer_classifier/degraded.json"
PROMPT = PromptVersion(name="p", template="{{n}}")
EVALUATORS = (EvaluatorSpec(id="exact", type="exact_match"),)
WAIT = 5  # seconds; only reached if a test is about to fail


def numbered(count: int) -> DatasetVersion:
    cases = tuple(
        TestCase(case_id=f"c{i:02}", inputs={"n": i}, expected="ok") for i in range(count)
    )
    return DatasetVersion(name="d", cases=cases)


class Scripted:
    """Answers "ok"; `behave` sees the case number first and may block or raise."""

    name = "mock"

    def __init__(self, behave: Callable[[int], None] = lambda _: None) -> None:
        self.started: list[int] = []
        self.finished: list[int] = []
        self._behave = behave
        self._lock = threading.Lock()

    def resolve_model(self, request: GenerationRequest) -> str:
        return "m"

    def generate(self, request: GenerationRequest) -> GenerationResult:
        number = int(request.messages[-1].content)
        with self._lock:
            self.started.append(number)
        self._behave(number)
        with self._lock:
            self.finished.append(number)
        return GenerationResult(provider="mock", requested_model="m", text="ok")


def stream(provider: Scripted, cases: int, workers: int) -> Any:
    request = GenerationRequest.from_text("x")
    evaluators = build_evaluators(EVALUATORS)
    return execute(numbered(cases), PROMPT, provider, evaluators, request, workers=workers)


# --- F1: latency of uncached calls only ---------------------------------------


def answered(latency: float, *, cached: bool = False) -> CaseResult:
    generation = GenerationResult(
        provider="mock", requested_model="m", latency_ms=latency, cached=cached
    )
    return CaseResult(case_id=f"c{latency}{cached}", generation=generation)


def failed_call() -> CaseResult:
    error = ProviderErrorInfo(kind=ProviderErrorKind.TIMEOUT, message="timed out")
    generation = GenerationResult(
        provider="mock", requested_model="m", latency_ms=9000, error=error
    )
    return CaseResult(case_id="e", generation=generation)


@pytest.mark.parametrize(
    ("results", "mean"),
    [
        ([answered(500)] + [answered(0, cached=True)] * 9, 500),
        ([answered(100), answered(300), answered(0, cached=True), failed_call()], 200),
        ([answered(0, cached=True)] * 3, None),  # unknown, never zero
        ([failed_call()], None),
        ([], None),
        ([answered(0)], 0),  # a measured zero stays a zero
    ],
)
def test_mean_latency_counts_uncached_successful_calls(
    results: list[CaseResult], mean: float | None
) -> None:
    assert compute_metrics(results, []).mean_latency_ms == mean


def test_real_cache_hits_do_not_dilute_latency() -> None:
    class Timed(Scripted):
        def generate(self, request: GenerationRequest) -> GenerationResult:
            return super().generate(request).model_copy(update={"latency_ms": 500.0})

    provider = ResilientProvider(Timed(), cache_size=10)
    results = [
        CaseResult(case_id=f"c{i}", generation=provider.generate(GenerationRequest.from_text("1")))
        for i in range(10)
    ]
    assert compute_metrics(results, []).mean_latency_ms == 500


# --- F3: no further work once a result cannot be kept --------------------------


@pytest.mark.parametrize("workers", [1, 4])
def test_every_case_runs_once_and_no_result_is_lost(workers: int) -> None:
    provider = Scripted()
    results = list(stream(provider, 11, workers))
    assert sorted(r.case_id for r in results) == [f"c{i:02}" for i in range(11)]
    assert sorted(provider.started) == list(range(11))


def test_a_slow_first_case_holds_nothing_else_back() -> None:
    release = threading.Event()

    def behave(number: int) -> None:
        if number == 0:
            assert release.wait(WAIT)

    provider = Scripted(behave)
    results = stream(provider, 12, 3)
    early = [next(results).case_id for _ in range(11)]  # all of them while case 0 still runs
    assert 0 not in provider.finished and "c00" not in early
    release.set()
    assert next(results).case_id == "c00"
    assert next(results, None) is None


def test_submitted_but_not_kept_never_exceeds_the_workers() -> None:
    provider = Scripted()
    for kept, _ in enumerate(stream(provider, 40, 3)):
        assert len(provider.started) - kept <= 3  # `kept` results are already the caller's


@pytest.mark.parametrize("workers", [1, 3])
@pytest.mark.parametrize("kept", [0, 2, 5])
def test_a_stopped_caller_submits_nothing_more(workers: int, kept: int) -> None:
    provider = Scripted()
    results = stream(provider, 20, workers)
    for _ in range(kept + 1):  # the last one is received and then fails to be kept
        next(results)
    results.close()
    submitted = kept + workers  # never more than the kept results plus the workers
    assert set(provider.started) <= set(range(submitted))
    assert sorted(provider.started) == sorted(provider.finished)


def test_queued_work_is_cancelled_while_the_others_are_in_flight() -> None:
    running, release = threading.Semaphore(0), threading.Event()

    def behave(number: int) -> None:
        if number in (0, 1):
            running.release()
            assert release.wait(WAIT)

    provider = Scripted(behave)
    results = stream(provider, 20, 3)
    assert next(results).case_id == "c02"  # 0 and 1 are still in flight
    assert running.acquire(timeout=WAIT) and running.acquire(timeout=WAIT)
    timer = threading.Timer(0.05, release.set)
    timer.start()
    results.close()  # as after a failed write
    timer.join()
    assert sorted(provider.started) == sorted(provider.finished) == [0, 1, 2]


def test_successful_results_are_handed_over_before_a_failure_is_raised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """All three finish in one batch, with the failure first in dataset order."""
    monkeypatch.setattr(runner, "wait", lambda futures, return_when: concurrent_wait(futures))

    def behave(number: int) -> None:
        if number == 0:
            raise KeyboardInterrupt

    provider = Scripted(behave)
    kept: list[str] = []
    with pytest.raises(KeyboardInterrupt):
        for result in stream(provider, 9, 3):
            kept.append(result.case_id)
    assert kept == ["c01", "c02"]
    assert sorted(provider.started) == [0, 1, 2]  # nothing new once a failure is visible


def test_closing_waits_for_calls_already_running() -> None:
    running, release = threading.Event(), threading.Event()

    def behave(number: int) -> None:
        if number == 1:
            running.set()
            assert release.wait(WAIT)

    provider = Scripted(behave)
    results = stream(provider, 10, 2)
    next(results)
    assert running.wait(WAIT)
    timer = threading.Timer(0.05, release.set)
    timer.start()
    results.close()  # returns only after case 1 has finished
    timer.join()
    assert 1 in provider.finished and set(provider.started) <= {0, 1}


def test_an_interrupt_inside_a_call_cancels_the_rest() -> None:
    release = threading.Event()

    def behave(number: int) -> None:
        if number == 0:
            assert release.wait(WAIT)  # still running when case 1 is interrupted
        if number == 1:
            raise KeyboardInterrupt

    provider = Scripted(behave)
    timer = threading.Timer(0.05, release.set)
    timer.start()
    with pytest.raises(KeyboardInterrupt):
        list(stream(provider, 20, 2))
    timer.join()
    assert sorted(provider.started) == [0, 1] and provider.finished == [0]


@pytest.mark.parametrize("error", [OSError("disk full"), KeyboardInterrupt()])
def test_a_failed_write_stops_the_provider_and_fails_the_run(
    settings: Settings, error: BaseException
) -> None:
    services = open_services(settings)
    real = services.runs.record
    stored: list[str] = []

    def record(run_id: str, result: CaseResult) -> None:
        if len(stored) == 2:
            raise error
        stored.append(run_id)
        real(run_id, result)

    services.runs.record = record  # type: ignore[method-assign]
    provider = Scripted()
    suite = EvaluationSuite(name="s", evaluators=EVALUATORS)
    try:
        with pytest.raises(type(error)):
            services.evaluation.run(numbered(30), PROMPT, suite, provider, workers=4)
        assert len(provider.started) <= 3 + 4
        assert services.runs.get(stored[0]).status is RunStatus.FAILED
    finally:
        services.close()


def test_saving_follows_completion_metrics_the_dataset_and_retrieval_the_case_id(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Dataset order, case-id order and completion order are deliberately all different.
    ids = ["m", "c", "x", "a", "q", "f", "b", "t"]
    data = DatasetVersion(
        name="shuffled",
        cases=tuple(
            TestCase(case_id=case_id, inputs={"n": position}, expected="ok")
            for position, case_id in enumerate(ids)
        ),
    )
    services = open_services(settings)
    real_record = services.runs.record
    saved: list[str] = []
    measured: list[str] = []
    release = threading.Event()
    over_the_bound: list[int] = []

    def record(run_id: str, result: CaseResult) -> None:
        real_record(run_id, result)
        saved.append(result.case_id)
        if len(saved) == len(ids) - 1:
            release.set()  # every case but the slow first one is already stored

    def behave(position: int) -> None:
        if len(provider.started) - len(saved) > 3:
            over_the_bound.append(position)
        if position == 0:
            assert release.wait(WAIT)

    def metrics(results: Any, evaluator_ids: Any) -> Any:
        measured.extend(result.case_id for result in results)
        return compute_metrics(results, evaluator_ids)

    services.runs.record = record  # type: ignore[method-assign]
    monkeypatch.setattr("sentinelqa.services.evaluation.compute_metrics", metrics)
    provider = Scripted(behave)
    suite = EvaluationSuite(name="s", evaluators=EVALUATORS)
    try:
        run = services.evaluation.run(data, PROMPT, suite, provider, workers=3)
        stored = [r.case_id for r in services.runs.results(run.run_id)]
        assert saved[-1] == "m" and saved != ids  # saved as they finished
        assert measured == ids  # metrics see dataset positions
        assert stored == sorted(ids) != ids  # retrieval stays by case id
        assert run.status is RunStatus.COMPLETED and run.metrics and run.metrics["passed"] == 8
        assert over_the_bound == []
    finally:
        services.close()


def test_a_failed_write_with_calls_in_flight_keeps_what_was_saved(settings: Settings) -> None:
    services = open_services(settings)
    real = services.runs.record
    saved: list[str] = []
    runs: list[str] = []
    release = threading.Event()

    def record(run_id: str, result: CaseResult) -> None:
        runs.append(run_id)
        if len(saved) == 2:
            threading.Timer(0.05, release.set).start()  # the blocked calls finish afterwards
            raise OSError("disk full")
        real(run_id, result)
        saved.append(result.case_id)

    def behave(number: int) -> None:
        if number in (0, 1):
            assert release.wait(WAIT)

    services.runs.record = record  # type: ignore[method-assign]
    provider = Scripted(behave)
    suite = EvaluationSuite(name="s", evaluators=EVALUATORS)
    try:
        with pytest.raises(OSError):
            services.evaluation.run(numbered(30), PROMPT, suite, provider, workers=3)
        # two saved, one refused, two still in flight: five calls, and no sixth
        assert sorted(provider.started) == sorted(provider.finished) == [0, 1, 2, 3, 4]
        assert sorted(r.case_id for r in services.runs.results(runs[0])) == sorted(saved)
        assert services.runs.get(runs[0]).status is RunStatus.FAILED
    finally:
        services.close()


# --- command line helpers -----------------------------------------------------


@pytest.fixture
def cli(tmp_path: Path) -> Iterator[Callable[..., int]]:
    def run(*extra: object, prompt: Path = PROMPT_FILE, data: Path | None = None) -> int:
        get_settings.cache_clear()
        arguments: list[object] = [
            "run",
            "--dataset", data or ROOT / "datasets/golden/customer_support.json",
            "--suite", SUITE,
            "--prompt", prompt,
            "--report-dir", tmp_path / "reports",
        ]  # fmt: skip
        return main([str(a) for a in [*arguments, *extra]])

    yield run
    get_settings.cache_clear()


def repeated(tmp_path: Path) -> Path:
    """Every golden case twice with identical inputs, so half are cache hits."""
    cases = [c | {"case_id": f"{c['case_id']}-{n}"} for c in GOLDEN["cases"] for n in (0, 1)]
    path = tmp_path / "repeated.json"
    path.write_text(json.dumps(GOLDEN | {"cases": cases}), "utf-8")
    return path


def test_cache_hits_are_shown(
    cli: Callable[..., int],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("MAX_CONCURRENT_REQUESTS", "1")  # so the repeat always finds the answer
    assert cli(data=repeated(tmp_path)) == 0
    assert "cache hits 16: not counted in the mean latency" in capsys.readouterr().out
    assert cli() == 0
    assert "cache hits" not in capsys.readouterr().out


# --- F2: budget exhaustion is named -------------------------------------------


@pytest.mark.parametrize(
    ("variable", "value", "reason"),
    [
        ("MAX_EVALUATION_REQUESTS", "10", "request budget exhausted: 6 case(s) not run"),
        ("EVALUATION_TOKEN_BUDGET", "1", "token budget exhausted: 16 case(s) not run"),
    ],
)
def test_an_exhausted_budget_names_the_limit_and_keeps_exit_2(
    cli: Callable[..., int],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    variable: str,
    value: str,
    reason: str,
) -> None:
    monkeypatch.setenv(variable, value)
    assert cli() == 2
    output = capsys.readouterr()
    assert f"{reason} (limit {variable}={value}). Raise it in the environment or .env" in output.out
    assert "errors by cause: provider:budget_exceeded" in output.out
    warned = "MAX_EVALUATION_REQUESTS=10" in output.err
    assert warned is (variable == "MAX_EVALUATION_REQUESTS")


def test_an_exhausted_budget_against_a_baseline_stays_inconclusive(
    cli: Callable[..., int],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli("--set-baseline", "main") == 0
    monkeypatch.setenv("MAX_EVALUATION_REQUESTS", "10")
    assert cli("--baseline", "main") == 2
    assert "request budget exhausted: 6 case(s)" in capsys.readouterr().out


@pytest.mark.parametrize(
    "environment",
    [{}, {"MAX_EVALUATION_REQUESTS": "16"}, {"COST_PROTECTION_ENABLED": "false",
                                             "MAX_EVALUATION_REQUESTS": "1"}],
)  # fmt: skip
def test_no_budget_message_when_nothing_is_exhausted(
    cli: Callable[..., int],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    environment: dict[str, str],
) -> None:
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    assert cli() == 0
    output = capsys.readouterr()
    printed = output.out + output.err
    assert "budget exhausted" not in printed and "request budget" not in printed
    assert "errors by cause" not in printed


# --- F5: safe report writing --------------------------------------------------


def leftovers(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir() if p.name.endswith((".tmp", ".bak")))


def contents(directory: Path) -> dict[str, str]:
    """Every file in the directory, including any staging or backup file."""
    return {p.name: p.read_text("utf-8") for p in directory.iterdir()}


OLD = {"a.json": "OLD1", "a.html": "OLD2"}


def publish(directory: Path) -> None:
    write_atomically({directory / "a.json": "NEW1", directory / "a.html": "NEW2"})


def previous(directory: Path, files: dict[str, str]) -> Path:
    directory.mkdir(exist_ok=True)
    for name, text in files.items():
        (directory / name).write_text(text, "utf-8")
    return directory


def fail_on(
    monkeypatch: pytest.MonkeyPatch,
    module: Any,
    name: str,
    calls: set[int],
    error: BaseException,
) -> None:
    """Make the numbered calls of `module.name` raise; the others do their work."""
    real = getattr(module, name)
    count = [0]

    def faulty(*args: Any, **kwargs: Any) -> Any:
        count[0] += 1
        if count[0] in calls:
            raise error
        return real(*args, **kwargs)

    monkeypatch.setattr(module, name, faulty)


RUN_ID = "0123456789abcdef0123456789abcdef"
REPORT_NAMES = (f"{RUN_ID}.json", f"{RUN_ID}.html")


def test_staging_and_backup_names_are_short(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = previous(tmp_path / "out", dict.fromkeys(REPORT_NAMES, "OLD"))
    used: list[str] = []
    real_replace, real_copy = os.replace, shutil.copyfile

    def replace(source: Any, destination: Any) -> None:
        used.append(Path(source).name)
        real_replace(source, destination)

    def copy(source: Any, destination: Any) -> None:
        used.append(Path(destination).name)
        real_copy(source, destination)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(shutil, "copyfile", copy)
    write_atomically({directory / name: "NEW" for name in REPORT_NAMES})
    assert sorted(name[-3:] for name in used) == ["bak", "bak", "tmp", "tmp"]
    assert all(re.fullmatch(r"\.[0-9a-f]{8}\.(tmp|bak)", name) for name in used)
    assert max(map(len, used)) == 13 < min(map(len, REPORT_NAMES))
    assert len(set(used)) == 4


@pytest.mark.parametrize("length", [230, 250, 259])
@pytest.mark.parametrize("existing", [False, True], ids=["new", "over-old"])
def test_reports_can_be_written_at_long_paths(tmp_path: Path, length: int, existing: bool) -> None:
    """Windows without long path support stops at 259 characters; other systems allow more."""
    padding = length - len(str(tmp_path)) - len(REPORT_NAMES[0]) - 2
    assert padding > 0, "the temporary directory is too deep for this test"
    directory = tmp_path / ("d" * padding)
    targets = [directory / name for name in REPORT_NAMES]
    assert len(str(targets[0])) == length
    if existing:
        previous(directory, dict.fromkeys(REPORT_NAMES, "OLD"))
    write_atomically(dict.fromkeys(targets, "NEW"))
    assert contents(directory) == dict.fromkeys(REPORT_NAMES, "NEW")


def predictable_names(monkeypatch: pytest.MonkeyPatch, *heads: str) -> None:
    """Make the writer draw these eight-character names, in this order."""
    values = iter(heads)
    monkeypatch.setattr(report_files, "uuid4", lambda: UUID(next(values).ljust(32, "0")))


@pytest.mark.parametrize("suffix", ["tmp", "bak"])
def test_a_name_already_in_use_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, suffix: str
) -> None:
    taken = f".aaaaaaaa.{suffix}"
    directory = previous(tmp_path / "out", OLD | {taken: "SOMEONE ELSE'S"})
    # two staging names are drawn first, then two backup names; the taken one comes up once
    staging = ["aaaaaaaa", "11111111", "22222222"] if suffix == "tmp" else ["11111111", "22222222"]
    backups = ["aaaaaaaa", "33333333", "44444444"] if suffix == "bak" else ["33333333", "44444444"]
    predictable_names(monkeypatch, *staging, *backups)
    publish(directory)
    assert contents(directory) == {"a.json": "NEW1", "a.html": "NEW2", taken: "SOMEONE ELSE'S"}


def test_running_out_of_names_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    taken = {".aaaaaaaa.tmp": "SOMEONE ELSE'S"}
    directory = previous(tmp_path / "out", OLD | taken)
    predictable_names(monkeypatch, *["aaaaaaaa"] * 100)
    with pytest.raises(FileExistsError):
        publish(directory)
    assert contents(directory) == OLD | taken


@pytest.mark.parametrize("before", [{}, OLD, {"a.json": "OLD1"}])
def test_both_reports_are_published_and_nothing_else_is_left(
    tmp_path: Path, before: dict[str, str]
) -> None:
    directory = previous(tmp_path / "out", before)
    publish(directory)
    assert contents(directory) == {"a.json": "NEW1", "a.html": "NEW2"}


@pytest.mark.parametrize("before", [{}, OLD])
@pytest.mark.parametrize("call", [1, 2], ids=["json", "html"])
@pytest.mark.parametrize("error", [OSError("disk full"), KeyboardInterrupt()])
def test_a_staging_failure_changes_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    before: dict[str, str],
    call: int,
    error: BaseException,
) -> None:
    directory = previous(tmp_path / "out", before)
    fail_on(monkeypatch, os, "fsync", {call}, error)
    with pytest.raises(type(error)):
        publish(directory)
    assert contents(directory) == before


@pytest.mark.parametrize("call", [1, 2])
def test_a_backup_failure_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, call: int
) -> None:
    directory = previous(tmp_path / "out", OLD)
    fail_on(monkeypatch, shutil, "copyfile", {call}, OSError("disk full"))
    with pytest.raises(OSError):
        publish(directory)
    assert contents(directory) == OLD


@pytest.mark.parametrize("before", [{}, OLD, {"a.json": "OLD1"}])
@pytest.mark.parametrize("call", [1, 2], ids=["json", "html"])
@pytest.mark.parametrize("error", [PermissionError("in use"), KeyboardInterrupt()])
def test_a_replacement_failure_restores_the_previous_pair(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    before: dict[str, str],
    call: int,
    error: BaseException,
) -> None:
    directory = previous(tmp_path / "out", before)
    fail_on(monkeypatch, os, "replace", {call}, error)
    with pytest.raises(type(error)):
        publish(directory)
    assert contents(directory) == before


def test_an_interrupt_just_after_a_replacement_is_still_undone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = previous(tmp_path / "out", OLD)
    real = os.replace
    count = [0]

    def replace(source: Any, destination: Any) -> None:
        real(source, destination)
        count[0] += 1
        if count[0] == 1:
            raise KeyboardInterrupt

    monkeypatch.setattr(os, "replace", replace)
    with pytest.raises(KeyboardInterrupt):
        publish(directory)
    assert contents(directory) == OLD


def test_a_failed_recovery_is_reported_and_the_backup_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = previous(tmp_path / "out", OLD)
    fail_on(monkeypatch, os, "replace", {2, 3}, PermissionError("in use"))  # 3 is the restore
    with pytest.raises(ReportRecoveryError) as caught:
        publish(directory)
    found = contents(directory)
    backup = next(name for name in found if name.endswith(".bak"))
    assert found == {"a.json": "NEW1", "a.html": "OLD2", backup: "OLD1"}
    assert "may not match each other" in str(caught.value) and backup in str(caught.value)


def test_a_new_report_that_cannot_be_removed_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = previous(tmp_path / "out", {})
    fail_on(monkeypatch, os, "replace", {2}, PermissionError("in use"))
    real = Path.unlink

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self.name == "a.json":
            raise PermissionError("in use")
        real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    with pytest.raises(ReportRecoveryError, match="is new and could not be removed"):
        publish(directory)
    assert contents(directory) == {"a.json": "NEW1"}


def old_content_survives(directory: Path) -> bool:
    return set(OLD.values()) <= set(contents(directory).values())


def moves(
    monkeypatch: pytest.MonkeyPatch,
    before: dict[int, BaseException] | None = None,
    after: dict[int, BaseException] | None = None,
) -> list[str]:
    """Raise before or after the numbered calls of os.replace; returns the targets attempted."""
    real = os.replace
    attempted: list[str] = []

    def replace(source: Any, destination: Any) -> None:
        attempted.append(Path(destination).name)
        number = len(attempted)
        if before and number in before:
            raise before[number]
        real(source, destination)
        if after and number in after:
            raise after[number]

    monkeypatch.setattr(os, "replace", replace)
    return attempted


def recovery_text(error: BaseException) -> str:
    """Where the recovery information is: the message, or the notes of an interrupt."""
    return str(error) + " ".join(getattr(error, "__notes__", []))


def interrupt_in(first: BaseException, second: BaseException) -> BaseException | None:
    """The interrupt the caller must see: the first one that happened."""
    return next((e for e in (first, second) if not isinstance(e, Exception)), None)


# Factories, not instances: notes added to a shared exception would leak into the next test.
Fault = Callable[[], BaseException]
FAULTS: list[Fault] = [lambda: PermissionError("in use"), KeyboardInterrupt, lambda: SystemExit(7)]


@pytest.mark.parametrize("first", FAULTS, ids=["error", "ctrl-c", "exit"])
@pytest.mark.parametrize("second", FAULTS, ids=["error", "ctrl-c", "exit"])
def test_an_incomplete_restore_keeps_the_backup_and_never_hides_an_interrupt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: Fault, second: Fault
) -> None:
    publishing, restoring = first(), second()
    directory = previous(tmp_path / "out", OLD)
    # move 2 publishes the second file; move 3 would restore the first, and never happens
    moves(monkeypatch, before={2: publishing, 3: restoring})
    with pytest.raises(BaseException) as caught:  # noqa: B017 - checked exactly below
        publish(directory)
    expected = interrupt_in(publishing, restoring)
    if expected is None:
        assert isinstance(caught.value, ReportRecoveryError)
        assert caught.value.__cause__ is publishing
    else:
        assert caught.value is expected
    found = contents(directory)
    (backup,) = [name for name in found if name.endswith(".bak")]
    assert found == {"a.json": "NEW1", "a.html": "OLD2", backup: "OLD1"}
    message = recovery_text(caught.value)
    assert str(directory / "a.json") in message and str(directory / backup) in message
    assert str(directory / "a.html") + " " not in message  # only the affected file is named


@pytest.mark.parametrize("kind", FAULTS[1:], ids=["ctrl-c", "exit"])
@pytest.mark.parametrize("when", ["before", "after"])
def test_an_interrupted_restore_still_restores_the_later_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: Fault, when: str
) -> None:
    interrupt = kind()
    before = {"a": "OLD-A", "b": "OLD-B", "c": "OLD-C"}
    directory = previous(tmp_path / "out", before)
    failures: dict[int, BaseException] = {3: PermissionError("in use")}
    afterwards: dict[int, BaseException] = {}
    # move 4 restores the first file, move 5 the second
    (failures if when == "before" else afterwards)[4] = interrupt
    attempted = moves(monkeypatch, before=failures, after=afterwards)
    with pytest.raises(BaseException) as caught:  # noqa: B017 - checked exactly below
        write_atomically({directory / name: f"NEW-{name}" for name in before})
    assert caught.value is interrupt
    assert attempted == ["a", "b", "c", "a", "b"]
    found = contents(directory)
    backups = [name for name in found if name.endswith(".bak")]
    if when == "before":  # the first file was never restored: say so and keep its backup
        (backup,) = backups
        assert found == {"a": "NEW-a", "b": "OLD-B", "c": "OLD-C", backup: "OLD-A"}
        assert str(directory / backup) in recovery_text(caught.value)
    else:  # it was restored before the interrupt: nothing to report, nothing left over
        assert found == before
        assert not getattr(caught.value, "__notes__", [])


@pytest.mark.parametrize("restore", ["works", "fails"])
def test_an_interrupted_publication_stays_an_interrupt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restore: str
) -> None:
    directory = previous(tmp_path / "out", OLD)
    interrupt = KeyboardInterrupt()
    faults: dict[int, BaseException] = {2: interrupt}
    if restore == "fails":
        faults[3] = PermissionError("in use")
    moves(monkeypatch, before=faults)
    with pytest.raises(KeyboardInterrupt) as caught:
        publish(directory)
    assert caught.value is interrupt
    if restore == "works":
        assert contents(directory) == OLD and not getattr(interrupt, "__notes__", [])
    else:
        assert old_content_survives(directory)
        assert "may not match each other" in recovery_text(interrupt)


def test_backups_survive_an_interrupt_outside_the_restore_of_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = previous(tmp_path / "out", OLD)
    fail_on(monkeypatch, os, "replace", {2}, PermissionError("in use"))

    def interrupted(replaced: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(report_files, "_restore", interrupted)
    with pytest.raises(KeyboardInterrupt):
        publish(directory)
    assert old_content_survives(directory)


def test_an_interrupted_removal_of_a_new_report_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = previous(tmp_path / "out", {})
    fail_on(monkeypatch, os, "replace", {2}, PermissionError("in use"))
    real = Path.unlink

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self.name == "a.json":
            raise KeyboardInterrupt
        real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    with pytest.raises(KeyboardInterrupt) as caught:
        publish(directory)
    assert "is new and could not be removed" in recovery_text(caught.value)
    assert contents(directory) == {"a.json": "NEW1"}


@pytest.mark.parametrize("failing", [{1}, {2}, {1, 2}, {2, 3}, {2, 4}])
@pytest.mark.parametrize("error", [OSError("disk full"), KeyboardInterrupt()])
def test_no_combination_of_failed_moves_loses_old_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: set[int], error: BaseException
) -> None:
    directory = previous(tmp_path / "out", OLD)
    fail_on(monkeypatch, os, "replace", failing, error)
    with pytest.raises(BaseException):  # noqa: B017 - which one depends on the combination
        publish(directory)
    assert old_content_survives(directory)


@pytest.mark.parametrize(
    ("failures", "message"),
    [({2}, "any earlier report for this run is"), ({2, 3}, "may not match each other")],
)
def test_the_command_line_says_what_state_the_reports_are_in(
    cli: Callable[..., int],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    failures: set[int],
    message: str,
) -> None:
    assert cli("--set-baseline", "main") == 0
    capsys.readouterr()
    assert cli("--baseline", "main") == 0
    run_id = capsys.readouterr().out.split("run ", 1)[1].split()[0]
    reports = tmp_path / "reports"
    pair = [reports / f"{run_id}.json", reports / f"{run_id}.html"]
    before = [p.read_bytes() for p in pair]
    fail_on(monkeypatch, os, "replace", failures, PermissionError("in use"))
    arguments = ["compare", "--run", run_id, "--baseline", "main", "--report-dir", str(reports)]
    assert main(arguments) == 3
    output = capsys.readouterr()
    assert message in output.err and "VERDICT: PASS" in output.out
    assert "computed and stored" in output.err
    if failures == {2}:
        assert [p.read_bytes() for p in pair] == before and leftovers(reports) == []


@pytest.mark.parametrize(("prompt", "verdict", "code"), [(PROMPT_FILE, "PASS", 0),
                                                        (DEGRADED, "REGRESSION", 1)])  # fmt: skip
def test_a_report_failure_is_told_apart_from_the_verdict(
    cli: Callable[..., int],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    prompt: Path,
    verdict: str,
    code: int,
) -> None:
    assert cli("--set-baseline", "main") == 0
    (tmp_path / "blocked").write_text("a file, not a directory")
    capsys.readouterr()
    assert cli("--baseline", "main", "--report-dir", tmp_path / "blocked", prompt=prompt) == 3
    output = capsys.readouterr()
    assert f"VERDICT: {verdict} (exit {code})" in output.out and "report: " not in output.out
    assert "error: the report could not be written" in output.err
    assert f"The {verdict} verdict above was computed and stored" in output.err
    # The advertised retry works and returns the verdict's own exit code.
    run_id = output.out.split("run ", 1)[1].split()[0]
    retry = ["compare", "--run", run_id, "--baseline", "main", "--report-dir", str(tmp_path / "ok")]
    assert main(retry) == code
    assert (tmp_path / "ok" / f"{run_id}.html").exists()


def test_a_report_failure_never_saves_a_baseline(
    cli: Callable[..., int], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "blocked").write_text("x")
    assert cli("--set-baseline", "main", "--report-dir", tmp_path / "blocked") == 3
    errors = capsys.readouterr().err
    assert "was executed and stored" in errors and "baseline not saved: main" in errors
    assert cli("--baseline", "main") == 3  # there is no such baseline


def test_the_demo_names_the_verdict_it_could_not_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    get_settings.cache_clear()
    (tmp_path / "blocked").write_text("x")
    arguments = ["demo", "--root", str(ROOT), "--report-dir", str(tmp_path / "blocked")]
    assert main(arguments) == 3
    assert "the PASS verdict for the baseline prompt" in capsys.readouterr().err


def test_report_errors_carry_no_content(tmp_path: Path) -> None:
    error = ReportError("the report could not be written to x (OSError)")
    assert "PRIVATE" not in str(error)
