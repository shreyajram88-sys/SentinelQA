"""The comparison sections of the HTML report repeat what the explanation holds."""

from collections.abc import Iterator
from typing import Any

import pytest
from test_classification import PROMPT, dataset, judge, provider
from test_html_sections import SCENARIOS, Page, report_of

from sentinelqa.core.config import Settings
from sentinelqa.domain.evaluation import EvaluationSuite, EvaluatorSpec, RegressionPolicy
from sentinelqa.reporting.html_report import render_html
from sentinelqa.workflows import open_services

LIMITS = "limit used by the tests"


@pytest.fixture
def services(settings: Settings) -> Iterator[Any]:
    opened = open_services(settings)
    yield opened
    opened.close()


def thresholds(report: dict[str, Any]) -> tuple[dict[str, list[str]], Page]:
    page = Page(render_html(report))
    return page.table("thresholds"), page


# --- thresholds --------------------------------------------------------------------


def test_every_recorded_setting_is_listed_as_a_default(services: Any) -> None:
    report = report_of(services, SCENARIOS["regression"](services))
    rows, page = thresholds(report)
    policy = report["explanation"]["thresholds"]["policy"]
    assert page.rows["thresholds"][0] == [
        "setting",
        "value",
        "compared with the default at report time",
    ]
    assert set(policy) <= set(rows)
    assert all(rows[name][1] == "default" for name in policy)
    assert rows["max_pass_rate_drop"][0] == "5%"
    assert rows["significance_level"][0] == "0.05"
    assert rows["min_cases"][0] == "10"
    assert rows["allow_model_change"][0] == "no"
    assert rows["category_max_drop"][0] == "not set"
    assert rows["metric_max_drop"][0] == rows["max_relative_increase"][0] == "none"
    assert "{" not in page.text["thresholds"] and "None" not in page.text["thresholds"]


def test_changed_settings_are_said_to_be_changed(services: Any) -> None:
    policy = RegressionPolicy(
        max_pass_rate_drop=0.0001,
        metric_max_drop={"exact": 0.125},
        significance_level=0.01,
        category_max_drop=0.2,
        max_unevaluated_passing_rate=0.0,
        max_newly_failing_rate=0.3,
        allow_parameter_change=True,
        max_relative_increase={"total_tokens": 0.5, "cost_usd": 2.0},
    )
    rows, _ = thresholds(report_of(services, judge(services, provider(), provider(), policy)))
    assert rows["max_pass_rate_drop"] == ["0.01%", "changed"]  # never rounded away
    assert rows["metric_max_drop"] == ["exact: 12.5%", "changed"]
    assert rows["significance_level"] == ["0.01", "changed"]
    assert rows["category_max_drop"] == ["20%", "changed"]
    assert rows["max_unevaluated_passing_rate"] == ["0%", "changed"]
    assert rows["max_newly_failing_rate"] == ["30%", "changed"]
    assert rows["allow_parameter_change"] == ["yes", "changed"]
    assert rows["max_relative_increase"] == ["cost_usd: +200%, total_tokens: +50%", "changed"]
    assert rows["max_metric_drop"] == ["5%", "default"]
    assert rows["confidence of intervals"] == ["99%"]


def test_the_limits_the_tests_used_come_from_the_report(services: Any) -> None:
    rows, page = thresholds(report_of(services, SCENARIOS["regression"](services)))
    start = [row[0] for row in page.rows["thresholds"]].index(LIMITS)
    assert {row[0]: row[1] for row in page.rows["thresholds"][start + 1 :]} == {
        "significance level": "0.05",
        "confidence of intervals": "95%",
        "unadjusted p-value that withholds a pass": "0.05",
        "category drop that counts once confirmed": "5%",
        "category drop that blocks unconfirmed": "10%",
        "category rules applied": "yes",
    }


@pytest.mark.parametrize(
    ("scenario", "shown"),
    [("one category", "no: a single category"), ("too many errors", "not reached")],
)
def test_category_rules_that_did_not_apply_say_why(
    services: Any, scenario: str, shown: str
) -> None:
    if scenario == "one category":
        found = judge(services, provider(), provider(), data=dataset(20, 20))
    else:
        found = SCENARIOS[scenario](services)
    rows, _ = thresholds(report_of(services, found))
    assert rows["category rules applied"] == [shown]


def test_an_older_comparison_without_analysis_says_unknown(services: Any) -> None:
    report = report_of(services, SCENARIOS["regression"](services))
    report["explanation"]["thresholds"]["derived"]["category_rules_applied"] = None
    report["explanation"]["categories"]["status"] = "unknown"
    rows, _ = thresholds(report)
    assert rows["category rules applied"] == ["unknown"]


def test_no_setting_is_judged_passed_or_failed(services: Any) -> None:
    report = report_of(services, SCENARIOS["regression"](services))
    _, page = thresholds(report)
    cells = {cell for row in page.rows["thresholds"] for cell in row}
    assert not cells & {"pass", "passed", "fail", "failed", "met", "exceeded", "status"}
    assert "no pass or fail is recorded per setting" in page.text["thresholds"]


@pytest.mark.parametrize("scenario", ["too many errors", "dataset changed"])
def test_settings_of_a_stopped_comparison_are_not_presented_as_applied(
    services: Any, scenario: str
) -> None:
    _, page = thresholds(report_of(services, SCENARIOS[scenario](services)))
    assert "stopped before any rate was tested" in page.text["thresholds"]
    _, complete = thresholds(report_of(services, SCENARIOS["regression"](services)))
    assert "stopped before" not in complete.text["thresholds"]


def test_a_run_without_a_comparison_has_no_thresholds(services: Any) -> None:
    found = judge(services, provider(), provider())
    page = Page(render_html(report_of(services, None, found.candidate_run_id)))
    assert page.rows["thresholds"] == []
    assert "No thresholds were applied" in page.text["thresholds"]


def test_hostile_names_in_settings_stay_text(services: Any) -> None:
    hostile = "<script>x</script>\"'&"
    suite = EvaluationSuite(
        name="s",
        policy=RegressionPolicy(metric_max_drop={hostile: 0.1}),
        evaluators=(EvaluatorSpec(id=hostile, type="exact_match"),),
    )
    old = services.evaluation.run(dataset(), PROMPT, suite, provider())
    services.evaluation.set_baseline("m", old.run_id)
    new = services.evaluation.run(dataset(), PROMPT, suite, provider())
    rows, page = thresholds(report_of(services, services.evaluation.compare(new.run_id, "m")))
    assert rows["metric_max_drop"] == [f"{hostile}: 10%", "changed"]
    assert "script" not in [tag for tag, _ in page.tags]
