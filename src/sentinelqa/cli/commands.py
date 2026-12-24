"""Thin command line layer over `sentinelqa.workflows`.

Exit codes: 0 pass or improvement, 1 regression, 2 inconclusive or incomplete, 3 error.
"""

import argparse
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import NoReturn

from pydantic import ValidationError

from sentinelqa.bootstrap import Services
from sentinelqa.budgets.usage_limits import BUDGET_SETTINGS
from sentinelqa.cli.gate_output import render_comparison
from sentinelqa.core.config import Settings, get_settings
from sentinelqa.core.exceptions import (
    ConflictError,
    NotFoundError,
    ReportError,
    SentinelQAError,
)
from sentinelqa.domain.evaluation import Comparison, RunMetrics
from sentinelqa.domain.generation import ProviderErrorKind
from sentinelqa.domain.runs import CaseResult, CaseStatus, RunRecord, Verdict
from sentinelqa.gate import render_summary, run_gate
from sentinelqa.storage.database import create_database_engine, upgrade_database
from sentinelqa.workflows import (
    STARTER_FILES,
    create_starter,
    evaluate,
    export_baseline,
    import_baseline,
    open_services,
    replay,
    run_demo,
    write_reports,
)

_EXIT = {Verdict.PASS: 0, Verdict.IMPROVEMENT: 0, Verdict.REGRESSION: 1}
WEAK_BASELINE = 0.5  # below this pass rate, saving a baseline prints a warning
DEMO_DATABASE = "sqlite:///./data/demo.db"


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # argparse exits 2 by default, which here means "inconclusive".
        self.print_usage(sys.stderr)
        self.exit(3, f"error: {message}\n")


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="sentinelqa")
    commands = parser.add_subparsers(dest="command", required=True)
    database = commands.add_parser("db", help="database maintenance")
    database.add_subparsers(dest="action", required=True).add_parser(
        "upgrade", help="apply migrations"
    )

    init = commands.add_parser("init", help="create a starter dataset, prompt and suite")
    init.add_argument("directory", type=Path, nargs="?", default=Path("."))

    run = commands.add_parser("run", help="evaluate a prompt against a dataset")
    for name in ("dataset", "prompt", "suite"):
        run.add_argument(f"--{name}", type=Path, required=True)
    run.add_argument(
        "--provider", choices=("mock", "groq", "ollama"), help="default: PROVIDER setting"
    )
    run.add_argument("--baseline", help="compare the run with this baseline")
    run.add_argument("--set-baseline", help="save the run as this baseline")
    run.add_argument("--replace", action="store_true", help="overwrite an existing baseline")
    run.add_argument("--report-dir", type=Path, default=Path("reports"))

    compare = commands.add_parser("compare", help="compare a stored run with a baseline")
    compare.add_argument("--run", required=True)
    compare.add_argument("--baseline", required=True)
    compare.add_argument("--report-dir", type=Path, default=Path("reports"))

    again = commands.add_parser("replay", help="repeat a stored run and compare the two")
    again.add_argument("--run", required=True)
    again.add_argument("--suite", type=Path, required=True, help="the suite the run used")
    again.add_argument(
        "--provider",
        choices=("mock", "groq", "ollama"),
        help="must be the run's own provider; required to repeat a groq run",
    )
    again.add_argument("--report-dir", type=Path, default=Path("reports"))

    baseline = commands.add_parser("baseline", help="keep a baseline in a file, for Git and CI")
    actions = baseline.add_subparsers(dest="action", required=True)
    export = actions.add_parser("export", help="write a saved baseline to a file")
    export.add_argument("name")
    export.add_argument("--output", type=Path, required=True)
    load = actions.add_parser("import", help="load a baseline from a file")
    load.add_argument("file", type=Path)
    for action in (export, load):
        action.add_argument("--replace", action="store_true", help="overwrite what is there")

    gate = commands.add_parser("gate", help="compare a prompt with its version in Git")
    gate.add_argument("--base-ref", required=True, help="Git revision to compare with")
    for name in ("dataset", "prompt", "suite"):
        gate.add_argument(f"--{name}", type=Path, required=True)
    gate.add_argument(
        "--provider", choices=("mock", "groq", "ollama"), help="default: PROVIDER setting"
    )
    gate.add_argument("--report-dir", type=Path, default=Path("reports/gate"))
    gate.add_argument("--summary", type=Path, help="append a Markdown summary to this file")

    demo = commands.add_parser("demo", help="run the offline regression demonstration")
    demo.add_argument("--root", type=Path, help="read the inputs from this source checkout")
    demo.add_argument("--report-dir", type=Path, default=Path("reports/demo"))
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    try:
        if arguments.command == "init":
            return _init(arguments.directory)
        settings = get_settings()
        if arguments.command == "gate":
            return _gate(arguments, settings)
        if arguments.command == "db":
            engine = create_database_engine(settings)
            upgrade_database(engine)
            engine.dispose()
            print("database is up to date")
            return 0
        if arguments.command == "replay":
            return _replay(arguments, settings)
        if arguments.command == "baseline":
            return _baseline(arguments, settings)
        if arguments.command == "demo":
            return _demo(arguments, settings)
        return _evaluate(arguments, settings)
    except SentinelQAError as exc:
        print(f"error: {exc}", file=sys.stderr)
    except ValidationError as exc:
        # Setting names and messages only; values may be secrets.
        fields = "; ".join(f"{e['loc']}: {e['msg']}" for e in exc.errors())
        print(f"error: invalid configuration: {fields}", file=sys.stderr)
    except Exception as exc:
        # A crash must never exit 1, which CI would read as a regression verdict.
        print(f"error: unexpected failure ({type(exc).__name__})", file=sys.stderr)
    return 3


def _evaluate(arguments: argparse.Namespace, settings: Settings) -> int:
    services = open_services(settings)
    try:
        if arguments.command == "run":
            if arguments.baseline:
                services.evaluation.baseline(arguments.baseline)  # fail before spending calls
            if arguments.set_baseline and not arguments.replace:
                _require_unused(services, arguments.set_baseline)
            run = evaluate(
                services,
                settings,
                dataset=arguments.dataset,
                prompt=arguments.prompt,
                suite=arguments.suite,
                provider=arguments.provider,
                warn=lambda text: print(text, file=sys.stderr),
            )
            _print_run(run, services.runs.results(run.run_id), settings)
        else:
            run = services.runs.get(arguments.run)
        comparison = None
        if arguments.baseline:
            comparison = services.evaluation.compare(run.run_id, arguments.baseline)
            _print_comparison(comparison)
        try:
            _, html = write_reports(services, run.run_id, arguments.report_dir, comparison)
        except ReportError as exc:
            _print_report_failure(exc, arguments, run, comparison)
            return 3
        print(f"report: {html}")
        if comparison:
            code = _exit_code(comparison.verdict)
        else:
            code = 2 if RunMetrics.model_validate(run.metrics).errored else 0
        if arguments.command == "run" and arguments.set_baseline:
            if code != 0:
                # A regressing or inconclusive run must never replace a good baseline.
                print(f"baseline not saved: the run did not pass ({arguments.set_baseline})")
                return code
            services.evaluation.set_baseline(
                arguments.set_baseline, run.run_id, replace=arguments.replace
            )
            print(f"baseline saved: {arguments.set_baseline}")
            _warn_if_weak(run)
        return code
    finally:
        services.close()


def _warn_if_weak(run: RunRecord) -> None:
    rate = RunMetrics.model_validate(run.metrics).pass_rate
    if rate is not None and rate < WEAK_BASELINE:
        print(
            f"warning: only {rate:.1%} of the cases passed. A baseline this weak has little room "
            "to get worse, so a later comparison can pass without showing much.",
            file=sys.stderr,
        )


def _init(directory: Path) -> int:
    for path in create_starter(directory):
        print(f"created {path}")
    inputs = " ".join(f"--{Path(name).stem} {path}" for name, path in STARTER_FILES.items())
    print("\nThe files are a small working example for the offline mock provider. Next, run")
    if directory != Path("."):
        print(f"  cd {directory}")
    print(f"  sentinelqa run {inputs} --set-baseline main")
    print("then edit evals/prompt.json and compare the change:")
    print(f"  sentinelqa run {inputs} --baseline main")
    print("Runs are stored in data/ and reports in reports/. Keep both out of Git.")
    return 0


def _replay(arguments: argparse.Namespace, settings: Settings) -> int:
    services = open_services(settings)
    try:
        result = replay(
            services, settings, arguments.run, arguments.suite, provider=arguments.provider
        )
        _print_run(result.run, services.runs.results(result.run.run_id), settings)
        print(f"  same answer in {result.same_answers} of {result.total} cases")
        _print_comparison(result.comparison)
        _, html = write_reports(
            services, result.run.run_id, arguments.report_dir, result.comparison
        )
        print(f"report: {html}")
        return _exit_code(result.comparison.verdict)
    finally:
        services.close()


def _baseline(arguments: argparse.Namespace, settings: Settings) -> int:
    services = open_services(settings)
    try:
        if arguments.action == "export":
            export_baseline(services, arguments.name, arguments.output, replace=arguments.replace)
            print(f"baseline {arguments.name} written to {arguments.output}")
        else:
            loaded = import_baseline(services, arguments.file, replace=arguments.replace)
            print(f"baseline saved: {loaded.name} (run {loaded.run_id})")
        return 0
    finally:
        services.close()


def _gate(arguments: argparse.Namespace, settings: Settings) -> int:
    result = run_gate(
        settings,
        base_ref=arguments.base_ref,
        dataset=arguments.dataset,
        prompt=arguments.prompt,
        suite=arguments.suite,
        report_directory=arguments.report_dir,
        provider=arguments.provider,
        warn=lambda text: print(text, file=sys.stderr),
    )
    for label, side in (("base", result.base), ("candidate", result.candidate)):
        if side:
            print(f"{label} prompt")
            _print_run(side.run, side.results, settings)
            print(f"report: {side.report}")
    if result.base is None:
        print(f"The base revision has no {arguments.prompt}; nothing to compare.")
        code = 0
    elif result.comparison is None:
        print("Cases of the base prompt did not execute, so nothing was compared.")
        code = 2
    else:
        _print_comparison(result.comparison)
        code = _exit_code(result.comparison.verdict)
    if arguments.summary:
        with arguments.summary.open("a", encoding="utf-8") as handle:
            handle.write(render_summary(result, code))
    return code


def _require_unused(services: Services, name: str) -> None:
    try:
        services.evaluation.baseline(name)
    except NotFoundError:
        return
    raise ConflictError(f"baseline already exists: {name} (use --replace)")


def _demo(arguments: argparse.Namespace, settings: Settings) -> int:
    settings = settings.model_copy(update={"database_url": DEMO_DATABASE})
    result = run_demo(arguments.root, settings, arguments.report_dir, announce=print)
    print("\nbaseline run")
    _print_run(result.baseline)
    for step in result.steps:
        print(f"\n{step.label}")
        _print_run(step.run)
        _print_comparison(step.comparison)
        print(f"report: {step.report}")
    if not result.as_expected:
        print("\nDEMO FAILED: expected PASS then REGRESSION", file=sys.stderr)
        return 3
    print("\nDemo succeeded: unchanged prompt PASS, degraded prompt REGRESSION (mock provider).")
    return 0


def _print_report_failure(
    error: ReportError,
    arguments: argparse.Namespace,
    run: RunRecord,
    comparison: Comparison | None,
) -> None:
    print(f"error: {error}", file=sys.stderr)
    if comparison:
        verdict = comparison.verdict.value.upper()
        print(
            f"  The {verdict} verdict above was computed and stored. Only the report failed: "
            "exit code 3 refers to that, not to the verdict.\n"
            f"  To write the report without calling the model again: sentinelqa compare "
            f"--run {run.run_id} --baseline {comparison.baseline_name} --report-dir <directory>",
            file=sys.stderr,
        )
    else:
        print(f"  Run {run.run_id} was executed and stored.", file=sys.stderr)
    if getattr(arguments, "set_baseline", None):
        print(f"  baseline not saved: {arguments.set_baseline}", file=sys.stderr)


def _print_run(
    run: RunRecord, results: Sequence[CaseResult] = (), settings: Settings | None = None
) -> None:
    m = RunMetrics.model_validate(run.metrics)
    rate = "n/a" if m.pass_rate is None else f"{m.pass_rate:.1%}"
    print(f"run {run.run_id} [{run.config.provider}/{run.config.model}]")
    print(f"  cases {m.total}: passed {m.passed}, failed {m.failed}, errored {m.errored}")
    print(f"  pass rate {rate}")
    for name, value in m.evaluator_pass_rates.items():
        print(f"    {name}: {'n/a' if value is None else format(value, '.1%')}")
    hits = sum(r.generation.cached for r in results)
    if hits:
        latency = "unknown" if m.mean_latency_ms is None else f"{m.mean_latency_ms:.1f} ms"
        print(f"  cache hits {hits}: not counted in the mean latency ({latency})")
    causes = Counter(r.error_category for r in results if r.status is CaseStatus.ERRORED)
    if causes:
        listed = ", ".join(f"{cause} {count}" for cause, count in sorted(causes.items(), key=str))
        print(f"  errors by cause: {listed}")
    if settings:
        _print_exhausted_budgets(results, settings)


def _print_exhausted_budgets(results: Sequence[CaseResult], settings: Settings) -> None:
    exhausted = Counter(
        r.generation.error.message
        for r in results
        if r.generation.error and r.generation.error.kind is ProviderErrorKind.BUDGET_EXCEEDED
    )
    for reason, count in sorted(exhausted.items()):
        field = BUDGET_SETTINGS.get(reason)
        if field:
            print(
                f"  {reason}: {count} case(s) not run (limit {field.upper()}="
                f"{getattr(settings, field)}). Raise it in the environment or .env and run again."
            )


def _exit_code(verdict: Verdict) -> int:
    return _EXIT.get(verdict, 2)


def _print_comparison(comparison: Comparison) -> None:
    print("\n".join(render_comparison(comparison, _exit_code(comparison.verdict))))
