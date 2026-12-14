"""The HTML page shows what the report dictionary holds: readably, escaped and self-contained."""

from collections.abc import Iterator
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from test_classification import PROMPT, dataset, judge, provider

from sentinelqa.core.config import Settings
from sentinelqa.domain.datasets import DatasetVersion, TestCase
from sentinelqa.domain.evaluation import (
    Comparison,
    EvaluationSuite,
    EvaluatorSpec,
    RegressionPolicy,
)
from sentinelqa.domain.generation import GenerationRequest
from sentinelqa.domain.runs import Verdict
from sentinelqa.providers.mock_provider import MockProvider
from sentinelqa.providers.resilient import ResilientProvider
from sentinelqa.reporting.html_report import render_html
from sentinelqa.reporting.html_sections import percent
from sentinelqa.reporting.json_report import build_report
from sentinelqa.workflows import open_services

SECTIONS = [
    "summary", "why", "method", "run", "thresholds", "overall", "evaluators", "categories",
    "gates", "totals", "exclusions", "errors", "drift",
    "metrics", "cases"
]  # fmt: skip


class Page(HTMLParser):
    """Sections by id, with their headings, text and table rows."""

    def __init__(self, page: str) -> None:
        super().__init__()
        self.order: list[str] = []
        self.text: dict[str, str] = {}
        self.rows: dict[str, list[list[str]]] = {}
        self.tags: list[tuple[str, dict[str, str | None]]] = []
        self._section = ""
        self._cell: list[str] | None = None
        self.feed(page)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        found = dict(attrs)
        self.tags.append((tag, found))
        if tag == "section":
            self._section = found["id"] or ""
            self.order.append(self._section)
            self.text[self._section], self.rows[self._section] = "", []
        elif tag == "tr" and self._section:
            self.rows[self._section].append([])
        elif tag in ("td", "th"):
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "section":
            self._section = ""
        elif tag in ("td", "th") and self._cell is not None:
            self.rows[self._section][-1].append("".join(self._cell))
            self._cell = None

    def handle_data(self, data: str) -> None:
        if self._section:
            self.text[self._section] += data + "\n"
        if self._cell is not None:
            self._cell.append(data)

    def table(self, section: str) -> dict[str, list[str]]:
        """Rows of a section keyed by their first cell."""
        return {row[0]: row[1:] for row in self.rows[section]}


@pytest.fixture
def services(settings: Settings) -> Iterator[Any]:
    opened = open_services(settings)
    yield opened
    opened.close()


def report_of(services: Any, comparison: Comparison | None, run_id: str = "") -> dict[str, Any]:
    run_id = comparison.candidate_run_id if comparison else run_id
    baseline = services.runs.get(comparison.baseline_run_id) if comparison else None
    old = services.runs.results(comparison.baseline_run_id) if comparison else None
    return build_report(
        services.runs.get(run_id), services.runs.results(run_id), comparison, baseline, old
    )


SCENARIOS: dict[str, Any] = {
    "pass": lambda s: judge(s, provider(), provider(), data=dataset(100)),
    "regression": lambda s: judge(s, provider(), provider(wrong=range(7))),
    "improvement": lambda s: judge(s, provider(wrong=range(8)), provider()),
    "inconclusive": lambda s: judge(s, provider(), provider(wrong=range(2))),
    "too many errors": lambda s: judge(s, provider(), provider(down=range(6))),
    "dataset changed": lambda s: judge(
        s, provider(), provider(), data=dataset(100), new_data=dataset(101)
    ),
}


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_each_outcome_is_explained_from_the_top_of_the_page(services: Any, name: str) -> None:
    report = report_of(services, SCENARIOS[name](services))
    text = render_html(report)
    page = Page(text)
    explanation = report["explanation"]
    assert page.order == SECTIONS
    assert page.table("summary")["verdict"] == [explanation["verdict"].upper()]
    found = explanation["verdict"]
    assert f'<p class="verdict verdict-{found}">Verdict: {found.upper()}</p>' in text
    assert f".verdict-{found}{{" in text  # each verdict the engine gives has its own colours
    for reason in explanation["reasons"]:
        assert reason["text"] in page.text["why"]
    for cause in explanation["causes"]:
        assert cause["label"] in page.text["why"]
    assert "{&#x27;" not in text and ">None<" not in text
    assert render_html(report) == text


def test_the_scenarios_cover_every_verdict_the_engine_gives(services: Any) -> None:
    found = {SCENARIOS[name](services).verdict for name in SCENARIOS}
    assert found == {Verdict.PASS, Verdict.REGRESSION, Verdict.IMPROVEMENT, Verdict.INCONCLUSIVE}


@pytest.mark.parametrize("verdict", list(Verdict))
def test_every_verdict_value_can_be_shown(services: Any, verdict: Verdict) -> None:
    report = report_of(services, SCENARIOS["regression"](services))
    report["explanation"]["verdict"] = verdict.value
    assert Page(render_html(report)).table("summary")["verdict"] == [verdict.value.upper()]


def test_reasons_come_before_warnings_and_causes_before_both(services: Any) -> None:
    # One case newly passes and three newly fail: too little to decide, and worth a warning.
    found = judge(services, provider(wrong=[5]), provider(wrong=range(3)))
    report = report_of(services, found)
    reasons = report["explanation"]["reasons"]
    blocking = [r["text"] for r in reasons if not r["is_warning"]]
    warnings = [r["text"] for r in reasons if r["is_warning"]]
    assert report["explanation"]["verdict"] == "inconclusive" and blocking and warnings
    why = Page(render_html(report)).text["why"]
    positions = [why.index(t) for t in ("Causes", "Reasons", blocking[0], "Warnings", warnings[0])]
    assert positions == sorted(positions)


def test_the_summary_counts_are_the_report_s_own(services: Any) -> None:
    tolerant = RegressionPolicy(max_error_rate=0.5)
    found = judge(services, provider(down=[0]), provider(wrong=[5], down=[1, 2]), tolerant)
    report = report_of(services, found)
    summary = Page(render_html(report)).table("summary")
    explanation = report["explanation"]
    assert summary["paired cases"] == [str(explanation["exclusions"]["paired"])] == ["17"]
    assert summary["excluded cases"] == ["3"]
    assert summary["errored cases (candidate)"] == ["2"]
    assert summary["errored cases (baseline)"] == ["1"]
    assert summary["newly failing"] == ["1"] and summary["newly passing"] == ["0"]
    assert summary["baseline"] == [f"m (run {found.baseline_run_id})"]


def test_counts_that_were_never_made_are_not_zero(services: Any) -> None:
    summary = Page(render_html(report_of(services, SCENARIOS["dataset changed"](services)))).table(
        "summary"
    )
    for name in ("paired cases", "excluded cases", "newly failing", "newly passing"):
        assert summary[name] == ["not evaluated (invalid comparison)"]
    assert summary["classification"] == ["invalid comparison"]


def test_a_run_without_a_comparison(services: Any) -> None:
    found = judge(services, provider(), provider())
    page = Page(render_html(report_of(services, None, found.candidate_run_id)))
    summary = page.table("summary")
    assert summary["verdict"] == ["none: not compared with a baseline"]
    assert summary["errored cases (candidate)"] == ["0"]
    assert summary["paired cases"] == ["not evaluated (not compared)"]
    assert summary["errored cases (baseline)"] == ["not evaluated (not compared)"]
    assert "not compared with a baseline" in page.text["why"]
    assert page.rows["run"][0] == ["field", "candidate"]
    assert "No rates were compared" in page.text["overall"]


def test_both_runs_are_shown_side_by_side(services: Any) -> None:
    found = SCENARIOS["regression"](services)
    page = Page(render_html(report_of(services, found)))
    assert page.rows["run"][0] == ["field", "candidate", "baseline"]
    run = page.table("run")
    assert run["run_id"] == [found.candidate_run_id, found.baseline_run_id]
    assert run["status"] == ["completed", "completed"]
    assert run["seed"] == ["not recorded", "not recorded"]
    assert run["evaluators"][0].startswith("exact (")


def test_evaluator_rates_are_rows_not_a_dictionary(services: Any) -> None:
    suite = EvaluationSuite(
        name="s",
        evaluators=(
            EvaluatorSpec(id="exact", type="exact_match"),
            EvaluatorSpec(id="again", type="exact_match"),
        ),
    )
    run = services.evaluation.run(dataset(), PROMPT, suite, provider(wrong=[0]))
    metrics = Page(render_html(report_of(services, None, run.run_id))).table("metrics")
    assert metrics["evaluator pass rate: exact"] == ["95.0%"]
    assert metrics["evaluator pass rate: again"] == ["95.0%"]
    assert "evaluator_pass_rates" not in metrics
    assert metrics["pass_rate"] == ["95.0%"]
    # The mock reports a latency of 0, which measures nothing.
    assert metrics["mean_latency_ms"] == ["not measured"]


def test_unknown_values_are_said_to_be_unknown(services: Any) -> None:
    found = judge(services, provider(), provider(down=range(20)))
    report = report_of(services, found)
    metrics = Page(render_html(report)).table("metrics")
    assert metrics["pass_rate"] == ["unknown"]
    assert metrics["evaluator pass rate: exact"] == ["unknown"]
    assert metrics["mean_latency_ms"] == ["unknown (not stored)"]
    assert metrics["total_tokens"] == ["unknown (not stored)"]
    assert metrics["estimated_cost_usd"] == ["unknown (not stored)"]


class Priced(MockProvider):
    def generate(self, request: GenerationRequest) -> Any:
        return (
            super()
            .generate(request)
            .model_copy(update={"latency_ms": 0.004, "estimated_cost_usd": 0.0000002})
        )


def test_small_values_never_read_as_zero(services: Any) -> None:
    suite = EvaluationSuite(name="s", evaluators=(EvaluatorSpec(id="exact", type="exact_match"),))
    run = services.evaluation.run(
        dataset(), PROMPT, suite, ResilientProvider(Priced(response="ok"))
    )
    metrics = Page(render_html(report_of(services, None, run.run_id))).table("metrics")
    assert metrics["mean_latency_ms"] == ["0.004 ms"]
    assert metrics["estimated_cost_usd"] == ["4e-06 USD"]


def test_a_run_without_metrics_says_why(services: Any) -> None:
    found = judge(services, provider(), provider())
    report = report_of(services, None, found.candidate_run_id)
    report["run"] = {**report["run"], "metrics": None, "status": "failed"}
    page = Page(render_html(report))
    assert "No metrics were stored for this run (status: failed)." in page.text["metrics"]


def test_hostile_names_stay_text_everywhere(services: Any) -> None:
    hostile = "<script>x</script>\"'&"
    data = DatasetVersion(
        name=f"dataset {hostile}",
        cases=tuple(
            TestCase(
                case_id=f"case{i} {hostile}",
                inputs={"n": i},
                expected="ok",
                category=f"<b>{i % 2}</b>",
            )
            for i in range(20)
        ),
    )
    tolerant = RegressionPolicy(max_error_rate=0.5)
    after = provider(wrong=range(7), down=[19])  # the engine quotes an excluded case's id
    found = judge(services, provider(), after, tolerant, data=data)
    report = report_of(services, found)
    report["run"] = {**report["run"], "run_id": f"run {hostile}"}
    report["comparison"] = {**report["comparison"], "baseline_name": f"base {hostile}"}
    text = render_html(report)
    page = Page(text)
    assert not {tag for tag, _ in page.tags} & {"script", "b", "img"}
    assert page.table("run")["dataset_name"][0] == f"dataset {hostile}"
    assert page.table("run")["run_id"][0] == f"run {hostile}"
    assert page.table("summary")["baseline"][0].startswith(f"base {hostile}")
    assert f"case0 {hostile}" in page.table("cases")
    assert f"case19 {hostile}" in page.text["why"]


def test_the_page_is_self_contained_and_fits_narrow_screens(services: Any) -> None:
    text = render_html(report_of(services, SCENARIOS["regression"](services)))
    page = Page(text)
    tags = [tag for tag, _ in page.tags]
    assert tags.count("style") == 1 and "script" not in tags and "link" not in tags
    assert not any(k in ("src", "href") or k.startswith("on") for _, a in page.tags for k in a)
    assert "url(" not in text and "@import" not in text
    metas = [attrs for tag, attrs in page.tags if tag == "meta"]
    assert {"name": "viewport", "content": "width=device-width, initial-scale=1"} in metas
    policy = next(a["content"] for a in metas if a.get("http-equiv") == "Content-Security-Policy")
    assert policy == "default-src 'none'; style-src 'unsafe-inline'"
    assert "overflow-x:auto" in text
    assert text.count("<table>") == text.count('<div class="scroll"><table>') > 0


def test_stored_responses_stay_in_the_case_table_only(settings: Settings, tmp_path: Path) -> None:
    marker = "PRIVATE-OUTPUT-51cd"
    stored = open_services(settings.model_copy(update={"store_response_content": True}))
    try:
        leaky = ResilientProvider(MockProvider(response=marker))
        page = Page(render_html(report_of(stored, judge(stored, provider(), leaky))))
    finally:
        stored.close()
    assert marker in page.text["cases"]
    assert not any(marker in page.text[name] for name in SECTIONS if name != "cases")


@pytest.mark.parametrize(
    ("value", "shown"),
    [(0.0, "0.0%"), (0.0003, "<0.1%"), (0.001, "0.1%"), (0.9996, ">99.9%"), (1.0, "100.0%")],
)
def test_rounding_never_hides_that_some_cases_differ(value: float, shown: str) -> None:
    assert percent(value) == shown
