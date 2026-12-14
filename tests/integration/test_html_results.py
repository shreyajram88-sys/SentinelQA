"""The comparison sections of the HTML report repeat what the explanation holds."""

from collections.abc import Iterator
from typing import Any

import pytest
from test_classification import PROMPT, dataset, judge, provider
from test_html_sections import SCENARIOS, Page, report_of

from sentinelqa.core.config import Settings
from sentinelqa.domain.evaluation import EvaluationSuite, EvaluatorSpec, RegressionPolicy
from sentinelqa.domain.generation import GenerationRequest, ProviderErrorInfo, ProviderErrorKind
from sentinelqa.providers.base import ProviderError
from sentinelqa.providers.mock_provider import MockProvider
from sentinelqa.providers.resilient import ResilientProvider
from sentinelqa.reporting import html_results as results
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


# --- overall and evaluators --------------------------------------------------------


def shown(report: dict[str, Any], name: str) -> tuple[list[list[str]], str]:
    page = Page(render_html(report))
    return page.rows[name], page.text[name]


def overall(report: dict[str, Any]) -> dict[str, str]:
    rows, _ = shown(report, "overall")
    return {row[0]: row[1] for row in rows[1:]}


def evaluators(report: dict[str, Any]) -> dict[str, dict[str, str]]:
    rows, _ = shown(report, "evaluators")
    return {row[0]: dict(zip(rows[0], row, strict=True)) for row in rows[1:]}


def two_evaluators(services: Any, wrong: range, ids: tuple[str, str] = ("exact", "again")) -> Any:
    suite = EvaluationSuite(
        name="s",
        evaluators=(
            EvaluatorSpec(id=ids[0], type="exact_match"),
            EvaluatorSpec(id=ids[1], type="contains"),
        ),
    )
    old = services.evaluation.run(dataset(), PROMPT, suite, provider())
    services.evaluation.set_baseline("m", old.run_id, replace=True)
    new = services.evaluation.run(dataset(), PROMPT, suite, provider(wrong=wrong))
    return report_of(services, services.evaluation.compare(new.run_id, "m"))


def test_the_overall_comparison_repeats_the_stored_evidence(services: Any) -> None:
    report = report_of(services, SCENARIOS["regression"](services))
    found = report["explanation"]["metrics"][0]
    rows = overall(report)
    assert rows == {
        "verdict of the comparison": "REGRESSION",
        "paired cases": "20",
        "baseline pass rate": "100.0%",
        "candidate pass rate": "65.0%",
        "difference": "-35.0%",
        "allowed drop": "5%",
        "result": "confirmed regression",
        "p-value": f"{found['p_value']:.3g}",
        "confidence interval": rows["confidence interval"],
        "worst-case difference": "-35.0%",
        "unevaluated passing cases allowed": "5%",
    }
    low, high = found["interval"]["low"], found["interval"]["high"]
    assert rows["confidence interval"] == f"{low:+.1%} to {high:+.1%} (95%, newcombe)"


@pytest.mark.parametrize(
    ("scenario", "result", "verdict"),
    [
        ("pass", "no decline observed", "PASS"),
        ("improvement", "no decline observed", "IMPROVEMENT"),
        ("inconclusive", "declined, not a confirmed regression", "INCONCLUSIVE"),
    ],
)
def test_the_overall_result_follows_the_stored_flags(
    services: Any, scenario: str, result: str, verdict: str
) -> None:
    rows = overall(report_of(services, SCENARIOS[scenario](services)))
    assert (rows["result"], rows["verdict of the comparison"]) == (result, verdict)


def test_missing_evidence_is_named_and_a_real_zero_is_zero(services: Any) -> None:
    report = report_of(services, SCENARIOS["pass"](services))
    assert overall(report)["difference"] == "0.0%"
    metric = report["explanation"]["metrics"][0]
    metric.update(pairs=None, p_value=None, interval=None, worst_case_difference=None)
    rows = overall(report)
    assert rows["paired cases"] == "unknown"
    assert rows["p-value"] == "not tested"
    assert rows["confidence interval"] == rows["worst-case difference"] == "not computed"
    assert rows["difference"] == "0.0%"


@pytest.mark.parametrize(
    ("difference", "expected"),
    [(-0.0, "0.0%"), (0.0, "0.0%"), (-0.0003, "-<0.1%"), (0.0003, "+<0.1%"), (-0.001, "-0.1%")],
)
def test_a_small_difference_never_reads_as_a_signed_zero(
    services: Any, difference: float, expected: str
) -> None:
    report = report_of(services, SCENARIOS["regression"](services))
    for metric in report["explanation"]["metrics"]:
        metric["difference"] = difference
    assert overall(report)["difference"] == expected
    assert evaluators(report)["exact"]["difference"] == expected


@pytest.mark.parametrize("scenario", ["too many errors", "dataset changed"])
def test_a_stopped_comparison_shows_no_rates(services: Any, scenario: str) -> None:
    report = report_of(services, SCENARIOS[scenario](services))
    words = report["explanation"]["classification"].replace("_", " ")
    for name in ("overall", "evaluators"):
        rows, body = shown(report, name)
        assert rows == []
        assert f"No rates were compared (classification: {words}). See Why." in body


def test_no_comparison_has_no_rates(services: Any) -> None:
    found = judge(services, provider(), provider())
    report = report_of(services, None, found.candidate_run_id)
    for name in ("overall", "evaluators"):
        rows, body = shown(report, name)
        assert rows == [] and "this run was not compared with a baseline" in body


def test_each_evaluator_has_a_row_of_stored_values(services: Any) -> None:
    report = two_evaluators(services, range(7))
    rows = evaluators(report)
    assert list(rows) == [m["name"] for m in report["explanation"]["metrics"][1:]]
    for found in report["explanation"]["metrics"][1:]:
        row = rows[found["name"]]
        assert row["paired cases"] == "20"
        assert row["difference"] == "-35.0%"
        assert row["p-value"] == f"{found['p_value']:.3g}"
        assert row["adjusted p-value"] == f"{found['adjusted_p_value']:.3g}"
        assert row["adjusted p-value"] != row["p-value"]
        assert row["confidence interval"].endswith("(95%, newcombe)")
        assert row["result"] in ("confirmed regression", "declined, not a confirmed regression")
    assert rows["exact"]["type/version"] == "exact_match/1"
    assert rows["again"]["type/version"] == "contains/1"
    _, body = shown(report, "evaluators")
    assert "adjusted together" in body and "does not by itself confirm a drop" in body


def test_evaluator_details_that_are_missing_are_not_guessed(services: Any) -> None:
    report = two_evaluators(services, range(7))
    report["run"]["config"]["evaluators"] = []
    for metric in report["explanation"]["metrics"]:
        metric.update(pairs=None, p_value=None, adjusted_p_value=None, interval=None)
    row = evaluators(report)["exact"]
    assert row["type/version"] == "not recorded"
    assert row["paired cases"] == "unknown"
    assert row["p-value"] == row["adjusted p-value"] == "not tested"
    assert row["confidence interval"] == "not computed"
    report["explanation"]["metrics"] = report["explanation"]["metrics"][:1]
    rows, body = shown(report, "evaluators")
    assert rows == [] and "No evaluator rates were recorded." in body


def test_hostile_evaluator_ids_stay_text(services: Any) -> None:
    hostile = "<script>x</script>\"'&"
    report = two_evaluators(services, range(7), (hostile, "again"))
    assert hostile in evaluators(report)
    assert "script" not in [tag for tag, _ in Page(render_html(report)).tags]


def test_the_old_baseline_table_is_gone_and_the_note_matches(services: Any) -> None:
    report = report_of(services, SCENARIOS["regression"](services))
    text = render_html(report)
    page = Page(text)
    assert "comparison" not in page.order and "Against baseline" not in text
    note = (
        "Verdicts are threshold-based and confirmed with exact McNemar tests on paired cases. "
        "Where they were computed, confidence intervals for the pass rate and evaluators are "
        "shown in the HTML report and recorded in the JSON report, under explanation. "
        "Categories have no intervals."
    )
    assert report["method_note"] == note
    assert note in page.text["method"]
    source = open(results.__file__, encoding="utf-8").read()
    for forbidden in ("engine.", "scipy", "compare(", "sum("):
        assert forbidden not in source


# --- wording and worst case ---------------------------------------------------------


def test_a_clear_decline_within_tolerance_is_not_called_a_regression(services: Any) -> None:
    before, after = provider(), provider(wrong=range(8))
    found = judge(services, before, after, data=dataset(200, 200))
    report = report_of(services, found)
    metric = report["explanation"]["metrics"][0]
    assert found.verdict.value == "pass"
    assert metric["difference"] == -0.04 and metric["allowed_drop"] == 0.05
    assert metric["p_value"] < 0.05 and metric["confirmed_regression"] is False
    rows = overall(report)
    assert rows["verdict of the comparison"] == "PASS"
    assert (rows["difference"], rows["allowed drop"]) == ("-4.0%", "5%")
    assert rows["result"] == "declined, not a confirmed regression"
    assert evaluators(report)["exact"]["result"] == "declined, not a confirmed regression"
    _, body = shown(report, "evaluators")
    assert "A regression also requires the observed drop to exceed the allowed drop." in body
    assert "follows the adjusted value" not in body


def partly_wrong(services: Any) -> dict[str, Any]:
    """Four answers only `contains` accepts, and one case the candidate could not evaluate."""

    def respond(request: GenerationRequest) -> str:
        number = int(request.messages[-1].content)
        if number == 4:
            raise ProviderError(ProviderErrorInfo(kind=ProviderErrorKind.SERVER, message="down"))
        return "ok and more" if number < 4 else "ok"

    suite = EvaluationSuite(
        name="s",
        policy=RegressionPolicy(max_error_rate=1.0, max_unevaluated_passing_rate=1.0),
        evaluators=(
            EvaluatorSpec(id="exact", type="exact_match"),
            EvaluatorSpec(id="loose", type="contains"),
        ),
    )
    old = services.evaluation.run(dataset(), PROMPT, suite, provider())
    services.evaluation.set_baseline("m", old.run_id, replace=True)
    model = ResilientProvider(MockProvider(responder=respond), max_retries=0)
    new = services.evaluation.run(dataset(), PROMPT, suite, model)
    found: dict[str, Any] = report_of(services, services.evaluation.compare(new.run_id, "m"))
    return found


def test_each_evaluator_shows_its_own_worst_case(services: Any) -> None:
    report = partly_wrong(services)
    stored = {m["name"]: m for m in report["explanation"]["metrics"]}
    rows = evaluators(report)
    assert (rows["loose"]["difference"], rows["loose"]["worst-case difference"]) == (
        "0.0%",
        "-5.0%",
    )
    assert rows["exact"]["difference"] == "-21.1%"
    assert rows["exact"]["worst-case difference"] == "-25.0%"
    for name in ("exact", "loose"):
        expected = f"{stored[name]['worst_case_difference']:+.1%}"
        assert rows[name]["worst-case difference"] == expected
    # The overall figure is a different one from `loose`, and is not borrowed.
    assert overall(report)["worst-case difference"] == "-25.0%"


def test_a_worst_case_that_was_not_stored_is_not_filled_in(services: Any) -> None:
    report = partly_wrong(services)
    metrics = {m["name"]: m for m in report["explanation"]["metrics"]}
    metrics["loose"]["worst_case_difference"] = None
    rows = evaluators(report)
    assert rows["loose"]["worst-case difference"] == "not recorded"
    assert rows["exact"]["worst-case difference"] == "-25.0%"
    assert overall(report)["worst-case difference"] == "-25.0%"


def test_the_worst_case_is_explained_and_the_overall_table_fits_phones(services: Any) -> None:
    report = report_of(services, SCENARIOS["regression"](services))
    _, body = shown(report, "overall")
    assert "The worst case fills each unknown result against the candidate." in body
    assert "every excluded case" not in body
    text = render_html(report)
    narrow = text[text.index("@media (max-width:40rem)") : text.index("</style>")]
    assert "#overall table" in narrow and "#overall td" in narrow
