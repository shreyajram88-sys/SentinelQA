"""File-to-report workflows used by the CLI. Business rules stay in the services."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sentinelqa.bootstrap import Services, build_services
from sentinelqa.core.config import Settings
from sentinelqa.core.exceptions import ConflictError, ReportError, ReportRecoveryError
from sentinelqa.domain.evaluation import Baseline, Comparison, RegressionPolicy, RunMetrics
from sentinelqa.domain.runs import RunRecord, RunStatus, Verdict
from sentinelqa.engine.evaluator import build_evaluators
from sentinelqa.loading import load_baseline, load_dataset, load_prompt, load_suite
from sentinelqa.providers.factory import build_provider
from sentinelqa.providers.mock_behaviours import build_mock
from sentinelqa.redaction import personal_data, redact_dataset, redact_prompt
from sentinelqa.reporting.files import write_atomically
from sentinelqa.reporting.html_report import render_html
from sentinelqa.reporting.json_report import build_report, render_json
from sentinelqa.storage.database import create_database_engine, upgrade_database

DEMO_BASELINE = "customer-support-demo"
EXAMPLES = Path(__file__).parent / "examples"  # ships in the package; no checkout is needed
STARTER_FILES = {name: f"evals/{name}" for name in ("dataset.json", "prompt.json", "suite.json")}


def create_starter(directory: Path) -> list[Path]:
    """Copy the example dataset, prompt and suite. Writes nothing if any of them exists."""
    files = {directory / name: EXAMPLES / source for source, name in STARTER_FILES.items()}
    existing = [str(path) for path in files if path.exists()]
    if existing:
        raise ConflictError(f"nothing was written, already exists: {', '.join(existing)}")
    write_atomically({path: source.read_text("utf-8") for path, source in files.items()})
    return list(files)


def open_services(settings: Settings) -> Services:
    """Apply pending migrations, then wire the services."""
    engine = create_database_engine(settings)
    try:
        upgrade_database(engine)
    finally:
        engine.dispose()
    return build_services(settings)


def evaluate(
    services: Services,
    settings: Settings,
    *,
    dataset: Path,
    prompt: Path,
    suite: Path,
    provider: str | None = None,
    warn: Callable[[str], None] = lambda _: None,
) -> RunRecord:
    loaded = load_suite(suite)
    name = provider or settings.provider
    mock = build_mock(loaded.mock_behaviour) if name == "mock" else None
    data, template = load_dataset(dataset), load_prompt(prompt)
    if settings.redact_pii:
        data, template = redact_dataset(data), redact_prompt(template)
    elif found := personal_data(data, template):
        listed = ", ".join(f"{kind} {count}" for kind, count in sorted(found.items()))
        warn(
            f"warning: the dataset or prompt seems to contain personal data ({listed}). It is sent "
            "to the model and stored as it is; set REDACT_PII=true to replace it"
        )
    model = build_provider(settings, name, mock=mock)
    limit = settings.max_evaluation_requests
    if settings.cost_protection_enabled and len(data.cases) > limit:
        warn(
            f"warning: the dataset has {len(data.cases)} cases and the request budget is "
            f"MAX_EVALUATION_REQUESTS={limit}; cases beyond it will not run unless the cache "
            "answers them"
        )
    return services.evaluation.run(
        data, template, loaded, model, workers=settings.max_concurrent_requests
    )


@dataclass(frozen=True)
class ReplayResult:
    run: RunRecord
    comparison: Comparison
    same_answers: int
    total: int


def replay(
    services: Services, settings: Settings, run_id: str, suite: Path, *, provider: str | None = None
) -> ReplayResult:
    """Repeat a stored run with its own dataset, prompt, model and policy, and compare the two.

    The database keeps only a hash of each evaluator's configuration, so the suite file is needed.
    """
    original = services.runs.get(run_id)
    config = original.config
    if original.status is not RunStatus.COMPLETED:
        raise ConflictError("only a completed run can be replayed")
    if provider is not None and provider != config.provider:
        raise ConflictError(f"the run used the {config.provider} provider, not {provider}")
    if config.provider == "groq" and provider is None:
        raise ConflictError("the run used a hosted model; add --provider groq to spend quota on it")
    loaded = load_suite(suite)
    if {e.ref for e in build_evaluators(loaded.evaluators)} != set(config.evaluators):
        raise ConflictError(f"the evaluators in {suite} are not the ones the run used")
    loaded = loaded.model_copy(
        update={
            "name": config.suite_name,
            "policy": RegressionPolicy.model_validate(config.model_dump(mode="json")["policy"]),
        }
    )
    data = services.catalog.dataset(config.dataset_name, config.dataset_hash)
    template = services.catalog.prompt(config.prompt_name, config.prompt_hash)
    if settings.redact_pii and personal_data(data, template):
        raise ConflictError(
            "the run was stored with personal data, which REDACT_PII=true does not let through; "
            "run the evaluation again instead"
        )
    # The recorded model, whatever the settings name today.
    settings = settings.model_copy(
        update={"groq_model": config.model, "ollama_model": config.model}
    )
    mock = build_mock(loaded.mock_behaviour) if config.provider == "mock" else None
    model = build_provider(settings, config.provider, mock=mock)
    run = services.evaluation.run(
        data,
        template,
        loaded,
        model,
        seed=config.seed,
        workers=settings.max_concurrent_requests,
    )
    before = {r.case_id: r.output_sha256 for r in services.runs.results(run_id)}
    after = {r.case_id: r.output_sha256 for r in services.runs.results(run.run_id)}
    same = sum(digest is not None and digest == after.get(case) for case, digest in before.items())
    comparison = services.evaluation.compare_replay(run.run_id, run_id)
    return ReplayResult(run, comparison, same, len(before))


def export_baseline(services: Services, name: str, path: Path, *, replace: bool = False) -> None:
    """Write the baseline as one JSON file: dataset, prompt and scores, never model answers."""
    if path.exists() and not replace:
        raise ConflictError(f"already exists: {path} (use --replace)")
    file = services.evaluation.export_baseline(name)
    text = json.dumps(file.model_dump(mode="json"), indent=2, sort_keys=True, ensure_ascii=False)
    write_atomically({path: text + "\n"})


def import_baseline(services: Services, path: Path, *, replace: bool = False) -> Baseline:
    return services.evaluation.import_baseline(load_baseline(path), replace=replace)


def write_reports(
    services: Services, run_id: str, directory: Path, comparison: Comparison | None = None
) -> tuple[Path, Path]:
    baseline = services.runs.get(comparison.baseline_run_id) if comparison else None
    baseline_results = services.runs.results(comparison.baseline_run_id) if comparison else None
    report = build_report(
        services.runs.get(run_id),
        services.runs.results(run_id),
        comparison,
        baseline,
        baseline_results,
    )
    json_path, html_path = directory / f"{run_id}.json", directory / f"{run_id}.html"
    try:
        write_atomically({json_path: render_json(report), html_path: render_html(report)})
    except ReportRecoveryError:
        raise  # says which files no longer match
    except Exception as exc:
        raise ReportError(
            f"the report could not be written to {directory} ({type(exc).__name__}); "
            "any earlier report for this run is unchanged"
        ) from exc
    return json_path, html_path


@dataclass(frozen=True)
class DemoStep:
    label: str
    run: RunRecord
    comparison: Comparison
    report: Path

    @property
    def metrics(self) -> RunMetrics:
        return RunMetrics.model_validate(self.run.metrics)


@dataclass(frozen=True)
class DemoResult:
    baseline: RunRecord
    steps: tuple[DemoStep, ...]

    @property
    def as_expected(self) -> bool:
        return [s.comparison.verdict for s in self.steps] == [Verdict.PASS, Verdict.REGRESSION]


def run_demo(
    root: Path | None,
    settings: Settings,
    report_directory: Path,
    announce: Callable[[str], None] = lambda _: None,
) -> DemoResult:
    """Baseline run, an unchanged re-run, then a degraded prompt. Always uses the mock.

    Without `root` it reads the example files inside the package.
    """
    if root is None:
        dataset, suite = EXAMPLES / "dataset.json", EXAMPLES / "suite.json"
        good, degraded = EXAMPLES / "prompt.json", EXAMPLES / "degraded_prompt.json"
    else:
        dataset = root / "datasets" / "golden" / "customer_support.json"
        suite = root / "suites" / "customer_support.json"
        prompts = root / "prompts" / "customer_classifier"
        good, degraded = prompts / "baseline.json", prompts / "degraded.json"
    services = open_services(settings)
    try:

        def run(prompt: Path) -> RunRecord:
            return evaluate(
                services,
                settings,
                dataset=dataset,
                prompt=prompt,
                suite=suite,
                provider="mock",
            )

        announce("Running the baseline prompt...")
        baseline = run(good)
        services.evaluation.set_baseline(DEMO_BASELINE, baseline.run_id, replace=True)
        steps = []
        for label, prompt in (
            ("baseline prompt, run again", good),
            ("degraded prompt", degraded),
        ):
            announce(f"Running the {label}...")
            candidate = run(prompt)
            comparison = services.evaluation.compare(candidate.run_id, DEMO_BASELINE)
            try:
                _, html = write_reports(services, candidate.run_id, report_directory, comparison)
            except ReportError as exc:
                raise ReportError(
                    f"{exc}; the {comparison.verdict.value.upper()} verdict for the {label} "
                    "was computed and stored"
                ) from exc
            steps.append(DemoStep(label, candidate, comparison, html))
        return DemoResult(baseline, tuple(steps))
    finally:
        services.close()
