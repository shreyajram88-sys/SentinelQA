import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from sentinelqa.bootstrap import Services
from sentinelqa.core.config import Settings
from sentinelqa.core.exceptions import ConflictError, EvaluatorError, NotFoundError
from sentinelqa.domain.datasets import DatasetVersion, TestCase
from sentinelqa.domain.evaluation import (
    Baseline,
    EvaluationSuite,
    EvaluatorSpec,
    RegressionPolicy,
    RunMetrics,
)
from sentinelqa.domain.generation import (
    GenerationRequest,
    GenerationResult,
    ProviderErrorInfo,
    ProviderErrorKind,
)
from sentinelqa.domain.prompts import PromptVersion
from sentinelqa.domain.runs import CaseStatus, RunRecord, RunStatus, Verdict
from sentinelqa.engine.regression_detector import compare
from sentinelqa.providers.base import ProviderError
from sentinelqa.providers.mock_provider import MockProvider
from sentinelqa.providers.resilient import ResilientProvider
from sentinelqa.workflows import open_services, write_reports

MARKER = "ZZ-RESPONSE-ZZ"
PROMPT = PromptVersion(name="p", template="{{n}}")


def dataset(size: int = 10, expected: str | None = MARKER) -> DatasetVersion:
    cases = tuple(
        TestCase(case_id=f"c{i:02}", inputs={"n": i}, expected=expected) for i in range(size)
    )
    return DatasetVersion(name="d", cases=cases)


def suite(policy: RegressionPolicy | None = None, **spec: Any) -> EvaluationSuite:
    spec = {"id": "exact", "type": "exact_match", **spec}
    return EvaluationSuite(
        name="s", evaluators=(EvaluatorSpec(**spec),), policy=policy or RegressionPolicy()
    )


def answering(wrong: int = 0, **options: Any) -> ResilientProvider:
    """Answer correctly except for the first `wrong` case numbers."""

    def respond(request: GenerationRequest) -> str:
        return "bad" if int(request.messages[-1].content) < wrong else MARKER

    return ResilientProvider(MockProvider(responder=respond, **options), max_retries=0)


@pytest.fixture
def services(settings: Settings) -> Iterator[Services]:
    built = open_services(settings)
    yield built
    built.close()


def metrics(run: RunRecord) -> RunMetrics:
    return RunMetrics.model_validate(run.metrics)


def baseline(services: Services, wrong: int = 0, **kwargs: Any) -> RunRecord:
    run = services.evaluation.run(dataset(), PROMPT, suite(), answering(wrong), **kwargs)
    services.evaluation.set_baseline("main", run.run_id)
    return run


def test_run_records_metadata_and_every_case(services: Services) -> None:
    run = services.evaluation.run(dataset(), PROMPT, suite(), answering(3), seed=7, workers=4)
    assert run.status is RunStatus.COMPLETED and run.completed_at
    config = run.config
    assert config.dataset_hash == dataset().content_hash
    assert config.prompt_hash == PROMPT.content_hash
    assert (config.provider, config.model, config.seed) == ("mock", "mock-1", 7)
    assert config.evaluators[0].version == "exact_match/1"
    found = metrics(run)
    assert (found.total, found.passed, found.failed, found.errored) == (10, 7, 3, 0)
    assert found.pass_rate == 0.7 and found.total_tokens and found.mean_latency_ms == 0
    stored = [r.case_id for r in services.runs.results(run.run_id)]
    assert stored == [f"c{i:02}" for i in range(10)]


def test_provider_errors_are_not_quality_failures(services: Services) -> None:
    def respond(request: GenerationRequest) -> str:
        number = int(request.messages[-1].content)
        if number == 0:
            raise ProviderError(ProviderErrorInfo(kind=ProviderErrorKind.SERVER, message="down"))
        if number == 1:
            raise RuntimeError("SECRET")
        return MARKER

    provider = ResilientProvider(MockProvider(responder=respond), max_retries=0)
    run = services.evaluation.run(dataset(), PROMPT, suite(), provider)
    found = metrics(run)
    assert (found.passed, found.failed, found.errored, found.provider_errors) == (8, 0, 2, 2)
    assert found.pass_rate == 1.0 and found.error_rate == 0.2
    results = services.runs.results(run.run_id)
    assert results[0].error_category == "provider:server"
    assert results[1].status is CaseStatus.ERRORED
    assert "SECRET" not in results[1].model_dump_json()
    with pytest.raises(ConflictError, match="execution errors"):
        services.evaluation.set_baseline("x", run.run_id)


def test_adapter_crash_without_wrapper_still_keeps_the_case(services: Services) -> None:
    class Broken(MockProvider):
        def generate(self, request: GenerationRequest) -> GenerationResult:
            raise RuntimeError("SECRET")

    run = services.evaluation.run(dataset(2), PROMPT, suite(), Broken())
    assert metrics(run).errored == 2 and metrics(run).pass_rate is None


def test_evaluator_and_render_errors_are_separate(services: Services) -> None:
    run = services.evaluation.run(dataset(expected=None), PROMPT, suite(), answering())
    found = metrics(run)
    assert (found.errored, found.evaluator_errors, found.provider_errors) == (10, 10, 0)
    assert found.evaluator_pass_rates == {"exact": None}

    other = PromptVersion(name="p", template="{{other}}")
    run = services.evaluation.run(dataset(), other, suite(), answering())
    assert metrics(run).render_errors == 10


def test_invalid_setup_creates_no_run(services: Services) -> None:
    with pytest.raises(EvaluatorError):
        services.evaluation.run(dataset(), PROMPT, suite(type="nope"), answering())
    for parameters in ({"top_p": 1}, {"temperature": "hot"}):
        bad = PromptVersion(name="p", template="{{n}}", parameters=parameters)
        with pytest.raises(ConflictError):
            services.evaluation.run(dataset(), bad, suite(), answering())


def test_crash_marks_the_run_failed(services: Services, monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[str] = []

    def explode(run_id: str, _: object) -> None:
        created.append(run_id)
        raise RuntimeError("disk full")

    monkeypatch.setattr(services.runs, "record", explode)
    with pytest.raises(RuntimeError):
        services.evaluation.run(dataset(), PROMPT, suite(), answering())
    assert services.runs.get(created[0]).status is RunStatus.FAILED


@pytest.mark.parametrize(
    ("before", "after", "verdict"),
    [
        (0, 0, Verdict.PASS),
        (0, 6, Verdict.REGRESSION),  # six one-way changes are the minimum for p < 0.05
        (0, 7, Verdict.REGRESSION),  # seven confirm the evaluator too, at alpha / 2
        (6, 0, Verdict.IMPROVEMENT),
    ],
)
def test_verdicts(services: Services, before: int, after: int, verdict: Verdict) -> None:
    baseline(services, before)
    run = services.evaluation.run(dataset(), PROMPT, suite(), answering(after))
    comparison = services.evaluation.compare(run.run_id, "main")
    assert comparison.verdict is verdict and comparison.method == "paired_threshold"
    assert comparison.deltas and comparison.reasons
    assert services.evaluation.comparisons(run.run_id) == [comparison]
    if verdict is Verdict.REGRESSION:
        assert comparison.newly_failing == tuple(f"c{i:02}" for i in range(after))
        confirmed = {"pass_rate", "exact"} if after == 7 else {"pass_rate"}
        assert {d.metric for d in comparison.deltas if d.regressed} == confirmed


@pytest.mark.parametrize(("drop", "verdict"), [(0.2, Verdict.PASS), (0.19, Verdict.INCONCLUSIVE)])
def test_thresholds_are_configurable(services: Services, drop: float, verdict: Verdict) -> None:
    baseline(services)
    policy = RegressionPolicy(max_pass_rate_drop=drop, max_metric_drop=drop)
    run = services.evaluation.run(dataset(), PROMPT, suite(policy), answering(2))
    assert services.evaluation.compare(run.run_id, "main").verdict is verdict


def test_per_metric_threshold_override(services: Services) -> None:
    baseline(services)
    policy = RegressionPolicy(max_pass_rate_drop=1, metric_max_drop={"exact": 0})
    run = services.evaluation.run(dataset(), PROMPT, suite(policy), answering(7))
    comparison = services.evaluation.compare(run.run_id, "main")
    assert [d.metric for d in comparison.deltas if d.regressed] == ["exact"]
    # Six failures are beyond the override but not confirmed at alpha / 2.
    run = services.evaluation.run(dataset(), PROMPT, suite(policy), answering(6))
    comparison = services.evaluation.compare(run.run_id, "main")
    assert comparison.verdict is Verdict.INCONCLUSIVE
    assert not any(d.regressed for d in comparison.deltas)


@pytest.mark.parametrize(
    ("change", "cause"),
    [
        ({"dataset": dataset(11)}, "dataset_changed"),
        ({"suite": suite(config={"case_sensitive": False})}, "evaluator_changed"),
        ({"suite": suite(id="renamed")}, "evaluator_changed"),
        ({"provider": answering(model="other")}, "config_changed"),
        ({"seed": 3}, "config_changed"),
        (
            {"prompt": PromptVersion(name="p", template="{{n}}", parameters={"max_tokens": 9})},
            "config_changed",
        ),
    ],
)
def test_incompatible_runs_are_inconclusive(
    services: Services, change: dict[str, Any], cause: str
) -> None:
    baseline(services)
    arguments: dict[str, Any] = {
        "dataset": dataset(),
        "prompt": PROMPT,
        "suite": suite(),
        "provider": answering(),
        **change,
    }
    run = services.evaluation.run(**arguments)
    comparison = services.evaluation.compare(run.run_id, "main")
    assert comparison.verdict is Verdict.INCONCLUSIVE
    assert cause in comparison.inconclusive_causes
    assert not comparison.deltas and not comparison.newly_failing


def test_model_change_can_be_allowed(services: Services) -> None:
    baseline(services)
    policy = RegressionPolicy(allow_model_change=True)
    run = services.evaluation.run(dataset(), PROMPT, suite(policy), answering(model="other"))
    assert services.evaluation.compare(run.run_id, "main").verdict is Verdict.PASS


def test_small_datasets_and_errors_are_inconclusive(services: Services) -> None:
    small = services.evaluation.run(dataset(3), PROMPT, suite(), answering())
    services.evaluation.set_baseline("small", small.run_id)
    again = services.evaluation.run(dataset(3), PROMPT, suite(), answering())
    result = services.evaluation.compare(again.run_id, "small")
    assert result.inconclusive_causes == ("insufficient_data",)

    baseline(services)
    missing_variable = PromptVersion(name="p", template="{{x}}")
    broken = services.evaluation.run(dataset(), missing_variable, suite(), answering())
    result = services.evaluation.compare(broken.run_id, "main")
    assert result.verdict is Verdict.INCONCLUSIVE
    assert result.inconclusive_causes == ("execution_errors",)


def test_a_candidate_with_no_evaluated_cases_is_inconclusive(services: Services) -> None:
    policy = RegressionPolicy(max_error_rate=1.0, min_cases=1)
    half = DatasetVersion(
        name="d",
        cases=(
            TestCase(case_id="a", inputs={"n": 1}, expected=MARKER),
            TestCase(case_id="b", inputs={"n": 2}),
        ),
    )
    both = EvaluationSuite(
        name="s",
        policy=policy,
        evaluators=(
            EvaluatorSpec(id="exact", type="exact_match"),
            EvaluatorSpec(id="short", type="length", config={"max_words": 1}),
        ),
    )
    first = services.evaluation.run(half, PROMPT, both, answering())
    services.evaluation.set_baseline("half", first.run_id)

    def unusable(request: GenerationRequest) -> str:
        raise ProviderError(ProviderErrorInfo(kind=ProviderErrorKind.SERVER, message="down"))

    provider = ResilientProvider(MockProvider(responder=unusable), max_retries=0)
    second = services.evaluation.run(half, PROMPT, both, provider)
    result = services.evaluation.compare(second.run_id, "half")
    assert result.verdict is Verdict.INCONCLUSIVE
    assert result.inconclusive_causes == ("insufficient_data",)


def test_missing_metric_is_inconclusive(services: Services) -> None:
    run = baseline(services)
    results = services.runs.results(run.run_id)
    without = metrics(run).model_copy(update={"evaluator_pass_rates": {}})
    candidate = run.model_copy(update={"metrics": without.model_dump(mode="json")})
    result = compare(Baseline(name="main", run_id=run.run_id), run, candidate, results, results,
                     RegressionPolicy())  # fmt: skip
    assert result.verdict is Verdict.INCONCLUSIVE
    assert result.inconclusive_causes == ("missing_metric",)

    unfinished = run.model_copy(update={"status": RunStatus.FAILED, "metrics": None})
    result = compare(Baseline(name="main", run_id=run.run_id), run, unfinished, results, [],
                     RegressionPolicy())  # fmt: skip
    assert "incomplete_run" in result.inconclusive_causes


def test_baseline_management(services: Services) -> None:
    run = baseline(services)
    assert services.evaluation.baseline("main").run_id == run.run_id
    with pytest.raises(ConflictError):
        services.evaluation.set_baseline("main", run.run_id)
    services.evaluation.set_baseline("main", run.run_id, replace=True)
    with pytest.raises(NotFoundError):
        services.evaluation.baseline("missing")


@pytest.mark.parametrize("store", [False, True])
def test_reports_and_database_respect_the_privacy_setting(
    settings: Settings, tmp_path: Path, store: bool
) -> None:
    services = open_services(settings.model_copy(update={"store_response_content": store}))
    reference = baseline(services)
    run = services.evaluation.run(dataset(expected="other"), PROMPT, suite(), answering())
    comparison = services.evaluation.compare(run.run_id, "main")
    json_path, html_path = write_reports(services, run.run_id, tmp_path / "out", comparison)
    write_reports(services, reference.run_id, tmp_path / "out")
    stored = "".join(r.model_dump_json() for r in services.runs.results(run.run_id))
    services.close()

    report = json.loads(json_path.read_text(encoding="utf-8"))
    assert report["comparison"]["verdict"] == "inconclusive"
    assert report["baseline"]["run_id"] == reference.run_id
    assert len(report["cases"]) == 10 and report["cases"][0]["output_sha256"]
    assert "threshold-based" in report["method_note"]
    page = html_path.read_text(encoding="utf-8")
    assert page.startswith("<!DOCTYPE html>") and "INCONCLUSIVE" in page
    assert (MARKER in json_path.read_text(encoding="utf-8")) is store
    assert (MARKER in page) is store
    assert (MARKER in stored) is store


def test_html_is_escaped(services: Services, tmp_path: Path) -> None:
    hostile = DatasetVersion(
        name="<script>alert(1)</script>",
        cases=(TestCase(case_id="<img src=x>", inputs={"n": 1}, expected="a"),),
    )
    run = services.evaluation.run(hostile, PROMPT, suite(), answering())
    _, html_path = write_reports(services, run.run_id, tmp_path)
    page = html_path.read_text(encoding="utf-8")
    assert "<script>" not in page and "<img" not in page
