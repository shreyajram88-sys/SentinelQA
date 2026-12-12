"""File-to-report workflows used by the CLI. Business rules stay in the services."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sentinelqa.bootstrap import Services, build_services
from sentinelqa.core.config import Settings
from sentinelqa.domain.evaluation import Comparison, RunMetrics
from sentinelqa.domain.runs import RunRecord, Verdict
from sentinelqa.loading import load_dataset, load_prompt, load_suite
from sentinelqa.providers.factory import build_provider
from sentinelqa.providers.mock_behaviours import build_mock
from sentinelqa.reporting.html_report import write_html
from sentinelqa.reporting.json_report import build_report, write_json
from sentinelqa.storage.database import create_database_engine, upgrade_database

DEMO_BASELINE = "customer-support-demo"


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
) -> RunRecord:
    loaded = load_suite(suite)
    name = provider or settings.provider
    mock = build_mock(loaded.mock_behaviour) if name == "mock" else None
    return services.evaluation.run(
        load_dataset(dataset),
        load_prompt(prompt),
        loaded,
        build_provider(settings, name, mock=mock),
        workers=settings.max_concurrent_requests,
    )


def write_reports(
    services: Services, run_id: str, directory: Path, comparison: Comparison | None = None
) -> tuple[Path, Path]:
    baseline = services.runs.get(comparison.baseline_run_id) if comparison else None
    report = build_report(
        services.runs.get(run_id), services.runs.results(run_id), comparison, baseline
    )
    json_path, html_path = directory / f"{run_id}.json", directory / f"{run_id}.html"
    write_json(report, json_path)
    write_html(report, html_path)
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
    root: Path,
    settings: Settings,
    report_directory: Path,
    announce: Callable[[str], None] = lambda _: None,
) -> DemoResult:
    """Baseline run, an unchanged re-run, then a degraded prompt. Always uses the mock."""
    files = {
        "dataset": root / "datasets" / "golden" / "customer_support.json",
        "suite": root / "suites" / "customer_support.json",
    }
    prompts = root / "prompts" / "customer_classifier"
    services = open_services(settings)
    try:

        def run(prompt: str) -> RunRecord:
            return evaluate(services, settings, prompt=prompts / prompt, provider="mock", **files)

        announce("Running the baseline prompt...")
        baseline = run("baseline.json")
        services.evaluation.set_baseline(DEMO_BASELINE, baseline.run_id, replace=True)
        steps = []
        for label, prompt in (
            ("baseline prompt, run again", "baseline.json"),
            ("degraded prompt", "degraded.json"),
        ):
            announce(f"Running the {label}...")
            candidate = run(prompt)
            comparison = services.evaluation.compare(candidate.run_id, DEMO_BASELINE)
            _, html = write_reports(services, candidate.run_id, report_directory, comparison)
            steps.append(DemoStep(label, candidate, comparison, html))
        return DemoResult(baseline, tuple(steps))
    finally:
        services.close()
