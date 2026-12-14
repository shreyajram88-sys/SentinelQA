"""The comparison sections of the HTML report repeat what the explanation holds."""

import html
import json
import re
from collections.abc import Iterator
from typing import Any

import pytest
from test_classification import PROMPT, dataset, judge, provider
from test_html_sections import SCENARIOS, Page, report_of

from sentinelqa.core.config import Settings
from sentinelqa.domain.datasets import DatasetVersion, TestCase
from sentinelqa.domain.evaluation import EvaluationSuite, EvaluatorSpec, RegressionPolicy
from sentinelqa.domain.generation import GenerationRequest, ProviderErrorInfo, ProviderErrorKind
from sentinelqa.providers.base import ProviderError
from sentinelqa.providers.mock_provider import MockProvider
from sentinelqa.providers.resilient import ResilientProvider
from sentinelqa.reporting import html_results as results
from sentinelqa.reporting.explanation import build_explanation
from sentinelqa.reporting.html_report import render_html
from sentinelqa.reporting.json_report import render_json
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


# --- categories ---------------------------------------------------------------------

COLUMNS = [
    "category", "paired cases", "excluded", "baseline", "candidate", "difference",
    "observed change", "p-value", "adjusted p-value", "confirmation",
]  # fmt: skip
UNRECORDED = "not recorded per category"
BOTH_LIMITS = (
    "The limits are the same for every category. A drop beyond 5% is a regression once "
    "confirmed, and already withholds a pass if its unadjusted p-value is at or below 0.05. "
    "A drop beyond 10% withholds a pass whatever its p-value."
)


def categories(report: dict[str, Any]) -> dict[str, dict[str, str]]:
    rows, _ = shown(report, "categories")
    return {row[0]: dict(zip(rows[0], row, strict=True)) for row in rows[1:]}


def compared(services: Any, size: int, first: int, wrong: range) -> dict[str, Any]:
    found = judge(services, provider(), provider(wrong=wrong), data=dataset(size, first))
    result: dict[str, Any] = report_of(services, found)
    return result


def test_each_category_has_a_row_of_stored_values(services: Any) -> None:
    report = compared(services, 40, 20, range(3))
    rows, _ = shown(report, "categories")
    assert rows[0] == COLUMNS
    items = report["explanation"]["categories"]["items"]
    assert [row[0] for row in rows[1:]] == [item["name"] for item in items] == ["a", "b"]
    first = categories(report)["a"]
    assert (first["paired cases"], first["excluded"]) == ("20", "0")
    assert (first["baseline"], first["candidate"]) == ("100.0%", "85.0%")
    assert (first["difference"], first["observed change"]) == ("-15.0%", "declined")
    assert first["p-value"] == f"{items[0]['p_value']:.3g}"
    assert first["adjusted p-value"] == f"{items[0]['adjusted_p_value']:.3g}"
    assert categories(report)["b"]["observed change"] == "no change"
    assert {row["confirmation"] for row in categories(report).values()} == {UNRECORDED}


def test_the_stored_order_and_values_are_shown_as_they_are(services: Any) -> None:
    report = compared(services, 40, 20, range(3))
    items = report["explanation"]["categories"]["items"]
    items[0].update(difference=0.25, p_value=0.123456, adjusted_p_value=0.654321)
    items.reverse()
    rows, _ = shown(report, "categories")
    assert [row[0] for row in rows[1:]] == ["b", "a"]  # not sorted by the page
    changed = categories(report)["a"]
    assert (changed["difference"], changed["observed change"]) == ("+25.0%", "rose")
    assert (changed["p-value"], changed["adjusted p-value"]) == ("0.123", "0.654")


def test_a_significant_category_drop_within_tolerance_passes(services: Any) -> None:
    report = compared(services, 400, 200, range(8))
    found = report["explanation"]["categories"]["items"][0]
    assert report["explanation"]["verdict"] == "pass"
    assert found["difference"] == -0.04 and found["adjusted_p_value"] < 0.05
    row = categories(report)["a"]
    assert (row["observed change"], row["confirmation"]) == ("declined", UNRECORDED)
    rows, body = shown(report, "categories")
    assert "confirmed regression" not in [cell for r in rows for cell in r]
    assert "requires a drop beyond the limit as well as the statistical evidence" in body


def test_a_regression_verdict_confirms_no_category_on_the_page(services: Any) -> None:
    report = compared(services, 200, 100, range(30))
    assert report["explanation"]["verdict"] == "regression"
    assert any(r["text"].startswith("category 'a'") for r in report["explanation"]["reasons"])
    assert {row["confirmation"] for row in categories(report).values()} == {UNRECORDED}
    _, body = shown(report, "categories")
    for sentence in (
        "Rates cover cases evaluated in both runs.",
        "Adjusted p-values are shared with the evaluators.",
        "does not record which category, if any, confirmed one. See Why.",
        "Categories have no confidence intervals.",
        BOTH_LIMITS,
    ):
        assert sentence in body
    assert "interval" not in [cell for row in shown(report, "categories")[0] for cell in row]


def test_one_limit_set_for_both_is_stated_once(services: Any) -> None:
    policy = RegressionPolicy(category_max_drop=0.125)
    report = report_of(services, judge(services, provider(), provider(), policy))
    _, body = shown(report, "categories")
    assert (
        "The limit is the same for every category. A drop beyond 12.5% is a regression once "
        "confirmed, and withholds a pass whatever its p-value."
    ) in body
    assert body.count("12.5%") == 1 and "unadjusted" not in body


def test_category_limits_use_the_stored_values(services: Any) -> None:
    report = compared(services, 40, 20, range(3))
    report["explanation"]["thresholds"]["derived"].update(
        category_confirmed_drop=0.0001, category_unconfirmed_drop=0.375, raw_evidence_level=0.01
    )
    _, body = shown(report, "categories")
    assert "A drop beyond 0.01% is a regression once confirmed" in body
    assert "if its unadjusted p-value is at or below 0.01." in body
    assert "A drop beyond 37.5% withholds a pass whatever its p-value." in body
    assert "0.05" not in results.categories(report)


@pytest.mark.parametrize(
    "change",
    [
        lambda t: t.pop("derived"),
        lambda t: t.update(derived=None),
        lambda t: t["derived"].pop("category_confirmed_drop"),
        lambda t: t["derived"].update(category_unconfirmed_drop=None),
        lambda t: t["derived"].pop("raw_evidence_level"),
    ],
    ids=["no derived", "null derived", "no confirmed", "null unconfirmed", "no raw level"],
)
def test_limits_that_are_not_stored_are_left_out(services: Any, change: Any) -> None:
    report = compared(services, 40, 20, range(3))
    change(report["explanation"]["thresholds"])
    # The section alone: the thresholds section has always expected these values.
    page = results.categories(report)
    assert "for every category" not in page and "0%." not in page
    assert "<table>" in page and "Categories have no confidence intervals." in page


def test_a_decline_between_the_limits_is_explained(services: Any) -> None:
    found = judge(services, provider(), provider(wrong=range(7)), data=dataset(200, 100))
    report = report_of(services, found)
    item = report["explanation"]["categories"]["items"][0]
    derived = report["explanation"]["thresholds"]["derived"]
    assert report["explanation"]["verdict"] == "inconclusive"
    assert item["difference"] == -0.07
    assert (f"{item['p_value']:.3g}", f"{item['adjusted_p_value']:.2g}") == ("0.0156", "0.094")
    assert (derived["category_confirmed_drop"], derived["category_unconfirmed_drop"]) == (0.05, 0.1)
    row = categories(report)["a"]
    assert (row["difference"], row["confirmation"]) == ("-7.0%", UNRECORDED)
    rows, body = shown(report, "categories")
    assert BOTH_LIMITS in body
    assert "confirmed regression" not in [cell for r in rows for cell in r]


def test_missing_category_values_are_named(services: Any) -> None:
    report = compared(services, 40, 20, range(3))
    item = report["explanation"]["categories"]["items"][0]
    item.update(
        baseline_rate=None, candidate_rate=None, difference=None,
        p_value=None, adjusted_p_value=None,
    )  # fmt: skip
    row = categories(report)["a"]
    assert [row[k] for k in ("baseline", "candidate", "difference", "observed change")] == [
        "unknown"
    ] * 4
    assert row["p-value"] == row["adjusted p-value"] == "not tested"
    assert "None" not in shown(report, "categories")[1]


def test_a_category_without_paired_cases_says_so(services: Any) -> None:
    tolerant = RegressionPolicy(max_error_rate=0.05)
    found = judge(
        services, provider(), provider(down=range(4)), tolerant, data=dataset(100, 4)
    )  # fmt: skip
    row = categories(report_of(services, found))["a"]
    assert row["paired cases"] == "0 (no paired cases)" and row["excluded"] == "4"
    assert row["difference"] == row["observed change"] == "unknown"
    assert row["p-value"] == row["adjusted p-value"] == "not tested"


def test_a_single_category_is_not_adjusted(services: Any) -> None:
    report = compared(services, 20, 20, range(2))
    (row,) = categories(report).values()
    assert row["adjusted p-value"] == "not applied"
    assert row["p-value"] == "0.5"
    _, body = shown(report, "categories")
    assert "No category rule or adjustment was applied: there is only one category." in body
    assert "for every category" not in body and "withholds a pass" not in body
    assert "shared with the evaluators" not in body


@pytest.mark.parametrize("scenario", ["too many errors", "dataset changed"])
def test_a_stopped_comparison_has_no_category_rows(services: Any, scenario: str) -> None:
    report = report_of(services, SCENARIOS[scenario](services))
    words = report["explanation"]["classification"].replace("_", " ")
    rows, body = shown(report, "categories")
    assert rows == []
    assert f"No categories were compared (classification: {words}). See Why." in body


def test_categories_without_a_comparison_or_an_analysis(services: Any) -> None:
    found = judge(services, provider(), provider())
    rows, body = shown(report_of(services, None, found.candidate_run_id), "categories")
    assert rows == [] and "not compared with a baseline" in body
    older = found.model_copy(update={"analysis": None})
    rows, body = shown(report_of(services, older), "categories")
    assert rows == [] and "Category results were not recorded." in body
    report = report_of(services, found)
    report["explanation"]["categories"] = {"status": "evaluated", "reason": None, "items": []}
    rows, body = shown(report, "categories")
    assert rows == [] and "No category results are recorded." in body


def test_many_hostile_and_long_category_names(services: Any) -> None:
    hostile = "<script>x</script>\"'&"
    names = [hostile, "c" * 100, *(f"group-{i:02}" for i in range(28))]
    data = DatasetVersion(
        name="d",
        cases=tuple(
            TestCase(case_id=f"c{i:03}", inputs={"n": i}, expected="ok", category=names[i % 30])
            for i in range(60)
        ),
    )
    found = judge(services, provider(), provider(wrong=range(3)), data=data)
    report = report_of(services, found)
    text = render_html(report)
    page = Page(text)
    assert sorted(row[0] for row in page.rows["categories"][1:]) == sorted(names)
    assert not {tag for tag, _ in page.tags} & {"script", "link", "img"}
    assert not any(k in ("src", "href") or k.startswith("on") for _, a in page.tags for k in a)
    assert "#categories td:first-child" in text


def test_a_report_with_no_thresholds_at_all_still_lists_categories(services: Any) -> None:
    report = compared(services, 40, 20, range(3))
    del report["explanation"]["thresholds"]
    # The section alone: the thresholds section has always expected this key.
    page = results.categories(report)
    assert page.count("<tr>") == 3 and "Categories have no confidence intervals." in page
    assert "for every category" not in page and "drop beyond 5%" not in page


# --- measurement gates --------------------------------------------------------------

GATE_COLUMNS = [
    "metric", "status", "outcome", "increase", "allowed increase", "confidence interval",
    "usable pairs", "required pairs", "unusable cases", "statistic", "resamples", "seed", "detail",
]  # fmt: skip
NUMBERS = ("increase", "confidence interval")


ALL = {"latency_ms": 0.1, "total_tokens": 0.1, "cost_usd": 0.1}


class Metered(MockProvider):
    """The mock, reporting a latency and a cost that differ from case to case."""

    def __init__(self, factor: float = 1.0) -> None:
        super().__init__(response="ok")
        self.factor = factor

    def generate(self, request: GenerationRequest) -> Any:
        n = int(request.messages[-1].content)
        update = {"latency_ms": (100 + n % 7) * self.factor, "estimated_cost_usd": 0.001 + n % 5}
        return super().generate(request).model_copy(update=update)


def gated(
    services: Any, *, size: int = 40, factor: float = 1.5, gates: dict[str, float] = ALL
) -> Any:
    """By default latency rises by half, with tokens and cost unchanged and all three gated."""
    policy = RegressionPolicy(max_relative_increase=gates)
    before, after = ResilientProvider(Metered()), ResilientProvider(Metered(factor))
    return judge(services, before, after, policy, data=dataset(size, size // 2))


def measured(services: Any, **options: Any) -> dict[str, Any]:
    return {"explanation": build_explanation(gated(services, **options))}


def gate_page(report: dict[str, Any]) -> tuple[dict[str, dict[str, str]], str, list[list[str]]]:
    page = Page(results.gates(report))
    rows = page.rows["gates"]
    found = {row[0]: dict(zip(rows[0], row, strict=True)) for row in rows[1:]}
    return found, page.text["gates"], rows


def one_gate(services: Any, **values: Any) -> dict[str, Any]:
    report = measured(services)
    block = report["explanation"]["measurements"]
    block["gates"] = [block["gates"][1] | values]
    return report


def test_each_gate_is_a_row_of_stored_values(services: Any) -> None:
    report = measured(services)
    stored = report["explanation"]["measurements"]["gates"]
    found, body, rows = gate_page(report)
    assert rows[0] == GATE_COLUMNS
    assert list(found) == ["cost (USD)", "latency", "total tokens"]  # by metric name
    assert "Gates were evaluated." in body
    latency = found["latency"]
    assert (latency["status"], latency["outcome"]) == ("measured", "regression")
    assert (latency["increase"], latency["allowed increase"]) == ("+50.0%", "+10%")
    assert latency["confidence interval"] == (
        "+50.0% to +50.0% (98.33%, paired percentile bootstrap)"
    )
    gate = stored[1]
    assert [latency[k] for k in ("usable pairs", "required pairs", "unusable cases")] == [
        str(gate[k]) for k in ("pairs", "required_pairs", "unusable_cases")
    ]
    assert latency["statistic"] == "median ratio"
    assert (latency["resamples"], latency["seed"]) == (str(gate["resamples"]), str(gate["seed"]))
    assert latency["detail"] == gate["detail"]
    assert found["total tokens"]["increase"] == "0.0%"
    assert not {"baseline", "candidate", "p-value", "difference"} & set(rows[0])


def test_the_note_explains_the_rules_and_the_adjusted_confidence(services: Any) -> None:
    _, body, _ = gate_page(measured(services))
    for sentence in (
        "Gates use bootstrap intervals on cases measured in both runs.",
        "only if the increase exceeds its limit and the whole interval lies above zero",
        "A gate can pass although its interval reaches beyond the limit; its detail says so.",
        "An inconclusive gate withholds a pass; it is not a confirmed regression.",
        "Confidence is adjusted for the number of configured gates (3 here)",
        "for example, at a 95% overall target, three gates use 98.33% each",
    ):
        assert sentence in body
    _, one, _ = gate_page(one_gate(services))
    assert "number of configured gates (1 here)" in one
    # With nothing evaluated there is no interval, and the note does not claim one.
    rows, stopped, _ = gate_page(measured(services, size=5))
    assert {row["confidence interval"] for row in rows.values()} == {"not measured"}
    assert "each computed interval is shown with its own" in stopped
    assert "each interval is shown" not in stopped and "each interval is shown" not in body


def test_an_inconclusive_gate_without_a_number(services: Any) -> None:
    report = measured(services, size=20, factor=1.0, gates={"latency_ms": 0.1})
    rows, body, _ = gate_page(report)
    row = rows["latency"]
    assert "The gates ran, but none produced a number." in body
    assert (row["status"], row["outcome"]) == ("no measurement", "inconclusive")
    assert row["increase"] == row["confidence interval"] == "not measured"
    assert row["detail"].startswith("latency_ms: only 20 usable pairs")
    assert "0.0%" not in " ".join(row[k] for k in NUMBERS)


def test_all_three_outcomes_are_the_stored_ones(services: Any) -> None:
    for outcome in ("pass", "regression", "inconclusive"):
        rows, _, _ = gate_page(one_gate(services, outcome=outcome))
        assert rows["latency"]["outcome"] == outcome


@pytest.mark.parametrize(
    ("case", "sentence", "status"),
    [
        ("stopped", "not evaluated: the comparison stopped before they ran. See Why.",
         "not evaluated"),
        ("not compared", "not evaluated: this run was not compared with a baseline.",
         "not evaluated"),
        ("no analysis", "Gate results were not recorded.", "unknown"),
    ],
)  # fmt: skip
def test_gates_without_results_say_why(
    services: Any, case: str, sentence: str, status: str
) -> None:
    if case == "stopped":
        report = measured(services, size=5)
    elif case == "no analysis":
        older = gated(services).model_copy(update={"analysis": None})
        report = {"explanation": build_explanation(older)}
    else:
        run = services.runs.get(gated(services).candidate_run_id)
        report = {"explanation": build_explanation(None, run=run)}
    rows, body, _ = gate_page(report)
    assert sentence in body
    for row in rows.values():
        assert row["status"] == status
        assert row["outcome"] == ("unknown" if status == "unknown" else "not evaluated")
        assert row["increase"] in ("unknown", "not measured")
        assert row["usable pairs"] == row["detail"] == "not recorded"
        assert row["allowed increase"] == "+10%"
    text = " ".join(cell for row in rows.values() for cell in row.values())
    assert not {"pass", "regression", "inconclusive"} & set(text.split())


@pytest.mark.parametrize(
    ("block", "sentence"),
    [
        ({"status": "not_configured", "reason": None, "gates": []},
         "No measurement gates were configured."),
        ({"status": "unknown", "reason": None, "gates": None},
         "Whether gates were configured is unknown."),
        ({"status": "evaluated", "reason": None, "gates": []}, "No gates are listed."),
        ({"status": "evaluated", "reason": None}, "No gate list is recorded."),
        ({"status": "not_evaluated", "reason": "new_reason", "gates": None},
         "Gates were not evaluated (reason: new reason)."),
        ({"status": "new_status", "reason": None, "gates": []}, "Gate status: new status."),
        ({}, "Measurement results were not recorded."),
        (None, "Measurement results were not recorded."),
    ],
)  # fmt: skip
def test_a_section_without_a_table_explains_itself(block: Any, sentence: str) -> None:
    rows, body, table_rows = gate_page({"explanation": {"measurements": block}})
    assert table_rows == [] and rows == {}
    assert sentence in body
    assert "bootstrap" not in body


def test_a_missing_single_result_is_unknown(services: Any) -> None:
    report = measured(services)
    gate = report["explanation"]["measurements"]["gates"][0]
    gate.update(dict.fromkeys(set(gate) - {"metric", "limit", "quantity"}), status="unknown")
    rows, _, _ = gate_page(report)
    row = rows["cost (USD)"]
    assert row["status"] == row["outcome"] == row["increase"] == "unknown"
    assert rows["latency"]["outcome"] == "regression"


def test_absent_fields_are_named_not_invented(services: Any) -> None:
    report = one_gate(services)
    report["explanation"]["measurements"]["gates"] = [{"metric": "latency_ms"}]
    (row,) = gate_page(report)[0].values()
    assert row["status"] == "unknown"
    assert [row[k] for k in GATE_COLUMNS[2:]] == ["not recorded"] * 11
    partial = one_gate(services, interval={"low": None, "high": 0.2})
    assert gate_page(partial)[0]["latency"]["confidence interval"] == "not recorded"
    bare = one_gate(services, interval={"low": -0.1, "high": 0.2})
    assert gate_page(bare)[0]["latency"]["confidence interval"] == "-10.0% to +20.0%"


def test_unknown_values_and_hostile_text_are_shown_as_text(services: Any) -> None:
    hostile = "<script>x</script><img src=x onerror=y>\"'&"
    report = one_gate(
        services, metric=hostile, status="odd_status", outcome="odd_outcome",
        statistic="odd_ratio", detail=hostile,
    )  # fmt: skip
    page = results.gates(report)
    (row,) = gate_page(report)[0].values()
    assert row["metric"] == row["detail"] == hostile
    assert (row["status"], row["outcome"]) == ("odd status", "odd outcome")
    assert row["statistic"] == "odd ratio"
    assert not {tag for tag, _ in Page(page).tags} & {"script", "img", "a"}


def test_gates_appear_on_the_page_in_order(services: Any) -> None:
    policy = RegressionPolicy(max_relative_increase={"total_tokens": 0.1})
    found = judge(services, provider(), provider(), policy, data=dataset(40))
    text = render_html(report_of(services, found))
    page = Page(text)
    assert page.order.index("categories") + 1 == page.order.index("gates")
    assert page.order.index("gates") + 1 == page.order.index("totals")
    assert page.table("gates")["total tokens"][:2] == ["measured", "pass"]
    assert not {tag for tag, _ in page.tags} & {"script", "link", "img"}
    assert not any(k in ("src", "href") or k.startswith("on") for _, a in page.tags for k in a)
    assert "default-src 'none'; style-src 'unsafe-inline'" in text
    assert "#gates td:first-child" in text and "#gates td:last-child{min-width" in text


# --- run totals -----------------------------------------------------------------------

ROWS = [
    "mean latency", "latency basis", "total tokens", "token basis", "estimated cost (USD)",
    "cost basis",
]  # fmt: skip
ENTRIES = {"latency": "mean_ms", "tokens": "total", "cost": "estimated_usd"}
VALUE_ROW = {"latency": "mean latency", "tokens": "total tokens", "cost": "estimated cost (USD)"}
BASIS_ROW = {"latency": "latency basis", "tokens": "token basis", "cost": "cost basis"}


def totals_page(report: dict[str, Any]) -> tuple[dict[str, list[str]], str, list[list[str]]]:
    page = Page(results.run_totals(report))
    rows = page.rows["totals"]
    return {row[0]: row[1:] for row in rows[1:]}, page.text["totals"], rows


def compared_runs(services: Any, **options: Any) -> dict[str, Any]:
    found: dict[str, Any] = report_of(services, gated(services, **options))
    return found


def with_entry(services: Any, group: str, value: Any, basis: str, reason: str | None) -> Any:
    """The candidate's stored entry replaced, to show each basis and reason."""
    report = compared_runs(services)
    entry = {ENTRIES[group]: value, "basis": basis, "reason": reason}
    report["explanation"]["measurements"]["run_totals"]["candidate"][group] = entry
    return report


def cell(report: dict[str, Any], row: str) -> str:
    return totals_page(report)[0][row][0]


def test_both_runs_and_every_row_are_shown(services: Any) -> None:
    report = compared_runs(services)
    stored = report["explanation"]["measurements"]["run_totals"]
    found, body, rows = totals_page(report)
    assert rows[0] == ["measure", "candidate", "baseline"]
    assert list(found) == ROWS
    assert found["mean latency"] == [
        f"{stored[side]['latency']['mean_ms']:,.1f} ms" for side in ("candidate", "baseline")
    ]
    assert found["total tokens"] == [
        f"{stored[side]['tokens']['total']:,}" for side in ("candidate", "baseline")
    ]
    assert found["estimated cost (USD)"][0].replace(",", "") == str(
        stored["candidate"]["cost"]["estimated_usd"]
    ).removesuffix(".0")
    assert found["latency basis"] == ["successful calls not answered by the cache"] * 2
    assert (
        found["token basis"] == found["cost basis"] == ["successful calls, cache hits included"] * 2
    )
    assert (
        "Whole-run stored totals, not the gates' paired values. Tokens include a cache hit's "
        "original count; a cache hit costs 0."
    ) in body


@pytest.mark.parametrize(
    ("group", "basis", "reason", "shown"),
    [
        ("latency", "unknown", "results_not_supplied",
         "5.0 ms (kept, not checked: results not supplied)"),
        ("latency", "unknown", "results_incomplete",
         "5.0 ms (kept, not checked: results incomplete)"),
        ("latency", "unknown", "cache_hits_present",
         "5.0 ms (coverage unknown: cache hits present)"),
        ("tokens", "successful_calls_including_cache_hits", "results_not_supplied",
         "5 (kept, not checked: results not supplied)"),
        ("cost", "successful_calls_including_cache_hits", "results_incomplete",
         "5 (kept, not checked: results incomplete)"),
        ("cost", "successful_calls_including_cache_hits", "new_reason", "5 (new reason)"),
    ],
)  # fmt: skip
def test_a_value_kept_with_a_reason_shows_both(
    services: Any, group: str, basis: str, reason: str, shown: str
) -> None:
    report = with_entry(services, group, 5, basis, reason)
    assert cell(report, VALUE_ROW[group]) == shown
    expected = "unknown" if basis == "unknown" else "successful calls, cache hits included"
    assert cell(report, BASIS_ROW[group]) == expected


@pytest.mark.parametrize(
    ("group", "basis", "reason", "shown"),
    [
        ("latency", "not_measured", "not_measured", "not measured"),
        ("latency", "unavailable", "not_stored", "no value recorded"),
        ("latency", "unavailable", "not_compared", "not compared"),
        ("latency", "unavailable", "run_not_supplied", "run record not supplied"),
        ("tokens", "successful_calls_including_cache_hits", "unknown_for_some_calls",
         "unknown: some successful calls did not report it"),
        ("cost", "successful_calls_including_cache_hits", "not_stored", "no value recorded"),
        ("cost", "new_basis", "new_reason", "unknown (new reason)"),
        ("cost", "new_basis", None, "not recorded"),
    ],
)  # fmt: skip
def test_a_missing_value_says_why_and_is_never_zero(
    services: Any, group: str, basis: str, reason: str | None, shown: str
) -> None:
    report = with_entry(services, group, None, basis, reason)
    assert cell(report, VALUE_ROW[group]) == shown
    assert cell(report, BASIS_ROW[group]) == "not applicable"


def test_an_unknown_basis_is_shown_as_words(services: Any) -> None:
    report = with_entry(services, "cost", 1.5, "new_basis", None)
    assert cell(report, "cost basis") == "new basis"
    report = with_entry(services, "cost", 1.5, None, None)  # type: ignore[arg-type]
    assert cell(report, "cost basis") == "not recorded"


def test_zero_tokens_and_cost_are_real_values(services: Any) -> None:
    for group in ("tokens", "cost"):
        report = with_entry(services, group, 0, "successful_calls_including_cache_hits", None)
        assert cell(report, VALUE_ROW[group]) == "0"


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        (0.0, "0"), (-0.0, "0"), (2.0, "2"), (2e-07, "0.0000002"),
        (1234567.891234, "1,234,567.891234"), (1234567.5, "1,234,567.5"),
        (0.1 + 0.2, "0.30000000000000004"), (1e22, "10,000,000,000,000,000,000,000"),
    ],
)  # fmt: skip
def test_a_cost_is_written_out_in_full(services: Any, value: float, shown: str) -> None:
    report = with_entry(services, "cost", value, "successful_calls_including_cache_hits", None)
    assert cell(report, "estimated cost (USD)") == shown
    stored = report["explanation"]["measurements"]["run_totals"]["candidate"]["cost"]
    assert stored["estimated_usd"] == value  # formatting does not change what is stored


def test_large_token_totals_are_grouped_and_latency_has_one_decimal(services: Any) -> None:
    report = with_entry(services, "tokens", 12345678, "successful_calls_including_cache_hits", None)
    assert cell(report, "total tokens") == "12,345,678"
    report = with_entry(services, "latency", 1234.5678, "uncached_successful_calls", None)
    assert cell(report, "mean latency") == "1,234.6 ms"


@pytest.mark.parametrize(
    ("flag", "sentence"),
    [
        (True, "measured the same way in both runs. That alone does not make them comparable."),
        (False, "It is not established that latency was measured the same way in both runs."),
        (None, "Whether latency was measured the same way is not recorded."),
    ],
)
def test_latency_comparability_is_stated_only_as_far_as_it_goes(
    services: Any, flag: bool | None, sentence: str
) -> None:
    report = compared_runs(services)
    totals = report["explanation"]["measurements"]["run_totals"]
    totals["latency_comparable"] = flag
    assert sentence in totals_page(report)[1]
    del totals["latency_comparable"]
    assert "is not recorded" in totals_page(report)[1]


def test_without_a_comparison_only_the_candidate_is_shown(services: Any) -> None:
    run_id = gated(services).candidate_run_id
    found, body, rows = totals_page(report_of(services, None, run_id))
    assert rows[0] == ["measure", "candidate"]
    assert all(len(values) == 1 for values in found.values())
    assert "There is no baseline to compare with." in body
    assert "measured the same way" not in body


def test_a_stopped_comparison_still_shows_its_totals(services: Any) -> None:
    report = compared_runs(services, size=5)
    assert report["explanation"]["classification"] == "insufficient_data"
    found, body, _ = totals_page(report)
    assert all(value.endswith(" ms") for value in found["mean latency"])
    assert "not evaluated" not in body
    assert "That alone does not make them comparable." in body


@pytest.mark.parametrize(
    "change",
    [
        lambda e: e.pop("measurements"),
        lambda e: e.update(measurements=None),
        lambda e: e["measurements"].pop("run_totals"),
        lambda e: e["measurements"].update(run_totals=None),
    ],
    ids=["no measurements", "null measurements", "no totals", "null totals"],
)
def test_absent_totals_are_said_to_be_absent(services: Any, change: Any) -> None:
    report = compared_runs(services)
    change(report["explanation"])
    found, body, rows = totals_page(report)
    assert rows == [] and found == {}
    assert "Run totals were not recorded." in body


@pytest.mark.parametrize(
    "change",
    [
        lambda t: t.pop("candidate"),
        lambda t: t.update(candidate=None),
        lambda t: t["candidate"].pop("cost"),
        lambda t: t["candidate"].update(cost={}),
    ],
    ids=["no side", "null side", "no entry", "empty entry"],
)
def test_a_partial_record_is_not_filled_in(services: Any, change: Any) -> None:
    report = compared_runs(services)
    change(report["explanation"]["measurements"]["run_totals"])
    found = totals_page(report)[0]
    assert found["estimated cost (USD)"][0] == found["cost basis"][0] == "not recorded"
    assert found["estimated cost (USD)"][1] != "not recorded"


def test_stored_text_in_totals_is_escaped(services: Any) -> None:
    hostile = "<script>x</script>\"'&"
    report = with_entry(services, "cost", None, hostile, hostile)
    page = results.run_totals(report)
    assert "script" not in [tag for tag, _ in Page(page).tags]
    assert hostile in cell(report, "estimated cost (USD)")


def test_totals_sit_between_gates_and_metrics_and_metrics_are_unchanged(services: Any) -> None:
    report = with_entry(
        services, "cost", 1234567.5, "successful_calls_including_cache_hits", None
    )  # fmt: skip
    text = render_html(report)
    page = Page(text)
    at = page.order.index("totals")
    assert page.order[at - 1 : at + 2] == ["gates", "totals", "exclusions"]
    assert page.table("totals")["estimated cost (USD)"][0] == "1,234,567.5"
    assert page.table("metrics")["estimated_cost_usd"] == ["1.23457e+06 USD"]  # as before
    assert not {tag for tag, _ in page.tags} & {"script", "link", "img"}
    assert "default-src 'none'; style-src 'unsafe-inline'" in text
    assert "#totals td:first-child" in text


# --- the list cap -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("size", "shown", "note"),
    [
        (0, 0, ""),
        (1, 1, ""),
        (199, 199, ""),
        (200, 200, ""),
        (201, 200, "1 more is in the JSON report."),
        (202, 200, "2 more are in the JSON report."),
        (100_000, 200, "99800 more are in the JSON report."),
    ],
)
def test_a_long_list_is_cut_at_two_hundred_in_its_own_order(
    size: int, shown: int, note: str
) -> None:
    items = list(range(size, 0, -1))  # deliberately not ascending
    original = list(items)
    first, more = results.capped(items)
    assert (list(first), more) == (original[:shown], note)
    assert items == original  # the source is never cut


# --- excluded cases ---------------------------------------------------------------------

EXCLUSION_COLUMNS = ["case ID", "category", "baseline status", "candidate status"]


def exclusions_page(report: dict[str, Any]) -> tuple[list[list[str]], str, dict[str, str]]:
    """The listed cases, the section text and the summary counts."""
    page = Page(results.exclusions(report))
    rows = page.rows["exclusions"]
    counts: dict[str, str] = {}
    if rows and rows[0] == ["measure", "value"]:
        counts = {row[0]: row[1] for row in rows[1:4]}
        rows = rows[4:]
    return rows, page.text["exclusions"], counts


def excluding(services: Any, down: range, size: int = 20) -> dict[str, Any]:
    tolerant = RegressionPolicy(max_error_rate=1.0)
    found = judge(services, provider(), provider(down=down), tolerant, data=dataset(size))
    report: dict[str, Any] = report_of(services, found)
    return report


def with_block(services: Any, **changes: Any) -> dict[str, Any]:
    report = excluding(services, range(2))
    report["explanation"]["exclusions"].update(changes)
    return report


def items_of(count: int) -> list[dict[str, str]]:
    return [
        {
            "case_id": f"z{count - n:05}",
            "category": "a",
            "baseline": "passed",
            "candidate": "errored",
        }
        for n in range(count)
    ]


def test_excluded_cases_are_listed_with_their_stored_counts(services: Any) -> None:
    report = excluding(services, range(3))
    block = report["explanation"]["exclusions"]
    rows, body, counts = exclusions_page(report)
    assert rows[0] == EXCLUSION_COLUMNS
    assert rows[1:] == [["c000", "a", "passed", "errored"], ["c001", "a", "passed", "errored"],
                        ["c002", "a", "passed", "errored"]]  # fmt: skip
    assert counts == {
        "paired cases": str(block["paired"]),
        "excluded cases": "3",
        "previously passing, now excluded": "3",
    }
    assert "An excluded case can also be an errored case." in body
    assert "more are in the JSON" not in body
    # Three different values, so that no field can stand in for another.
    block.update(paired=41, total=7, previously_passing_now_excluded=2)
    assert exclusions_page(report)[2] == {
        "paired cases": "41",
        "excluded cases": "7",
        "previously passing, now excluded": "2",
    }


def test_no_exclusions_is_a_real_zero(services: Any) -> None:
    rows, body, counts = exclusions_page(excluding(services, range(0)))
    assert rows == [] and "No cases were excluded." in body
    assert counts["excluded cases"] == "0" and counts["previously passing, now excluded"] == "0"


@pytest.mark.parametrize(
    ("status", "reason", "sentence"),
    [
        ("not_evaluated", "not_compared", "this run was not compared with a baseline."),
        ("not_evaluated", "invalid_comparison",
         "Cases were not checked for exclusion (reason: invalid comparison)."),
        ("not_evaluated", "new_reason", "(reason: new reason)."),
        ("not_evaluated", None, "Cases were not checked for exclusion."),
        ("unknown", None, "Exclusion information is unknown."),
        ("new_status", "new_reason", "Exclusion status: new status (reason: new reason)."),
        (None, None, "Exclusion status was not recorded."),
    ],
)  # fmt: skip
def test_each_status_is_explained_and_null_counts_are_not_zero(
    services: Any, status: str | None, reason: str | None, sentence: str
) -> None:
    report = with_block(
        services, status=status, reason=reason, paired=None, total=None,
        previously_passing_now_excluded=None, items=None,
    )  # fmt: skip
    rows, body, counts = exclusions_page(report)
    assert rows == [] and sentence in body
    assert "0" not in counts.values() and "No cases were excluded." not in body
    assert set(counts.values()) <= {"not recorded"}


def test_the_real_reports_without_exclusion_results_say_why(services: Any) -> None:
    changed = report_of(services, SCENARIOS["dataset changed"](services))
    assert "(reason: invalid comparison)." in exclusions_page(changed)[1]
    run_id = gated(services).candidate_run_id
    alone = report_of(services, None, run_id)
    rows, body, counts = exclusions_page(alone)
    assert rows == [] and counts == {} and "not compared with a baseline" in body


@pytest.mark.parametrize(
    "change",
    [lambda e: e.pop("exclusions"), lambda e: e.update(exclusions=None),
     lambda e: e.update(exclusions={})],
    ids=["no block", "null block", "empty block"],
)  # fmt: skip
def test_a_missing_exclusion_block_is_not_recorded(services: Any, change: Any) -> None:
    report = excluding(services, range(2))
    change(report["explanation"])
    rows, body, counts = exclusions_page(report)
    assert rows == [] and counts == {}
    assert "Exclusion results were not recorded." in body


def test_missing_fields_are_said_to_be_missing(services: Any) -> None:
    report = excluding(services, range(2))
    block = report["explanation"]["exclusions"]
    for key in ("paired", "total", "previously_passing_now_excluded", "items"):
        del block[key]
    rows, body, counts = exclusions_page(report)
    assert set(counts.values()) == {"not recorded"}
    assert rows == [] and "The list of excluded cases was not recorded." in body
    partial = with_block(services, items=[{"case_id": "x"}])
    assert exclusions_page(partial)[0][1] == ["x", "not recorded", "not recorded", "not recorded"]
    unlisted = with_block(services, items=[], total=2)
    assert "No excluded cases are listed." in exclusions_page(unlisted)[1]


def test_every_side_status_is_shown_and_unknown_ones_are_kept(services: Any) -> None:
    states = ["passed", "failed", "errored", "unscored", "missing", "new_state"]
    items = [
        {"case_id": state, "category": "a", "baseline": state, "candidate": state}
        for state in states
    ]
    rows = exclusions_page(with_block(services, items=items))[0]
    shown = [row[2] for row in rows[1:]]
    assert shown == ["passed", "failed", "errored", "unscored", "missing", "new state"]


@pytest.mark.parametrize("count", [1, 199, 200, 201, 5000])
def test_the_list_is_capped_but_the_counts_are_not(services: Any, count: int) -> None:
    report = with_block(services, items=items_of(count), total=count)
    rows, body, counts = exclusions_page(report)
    assert [row[0] for row in rows[1:]] == [i["case_id"] for i in items_of(count)][:200]
    assert counts["excluded cases"] == str(count)
    assert len(report["explanation"]["exclusions"]["items"]) == count
    if count <= 200:
        assert "in the JSON report" not in body
    else:
        more = "1 more is" if count == 201 else f"{count - 200} more are"
        assert f"{more} in the JSON report." in body


def test_a_real_run_with_many_exclusions_keeps_them_all_in_json(services: Any) -> None:
    report = excluding(services, range(250), size=300)
    rows, body, counts = exclusions_page(report)
    assert len(rows) == 201 and counts["excluded cases"] == "250"
    assert rows[1][0] == "c000" and rows[200][0] == "c199"
    assert "50 more are in the JSON report." in body
    stored = json.loads(render_json(report))["explanation"]["exclusions"]["items"]
    assert len(stored) == 250


def test_hostile_case_names_stay_text(services: Any) -> None:
    hostile = "<script>x</script>\"'&<img src=x onerror=y>"
    items = [{"case_id": hostile, "category": hostile, "baseline": hostile, "candidate": "passed"}]
    listed = with_block(services, items=items)
    assert exclusions_page(listed)[0][1][:3] == [hostile, hostile, hostile]
    # A reason is only shown when the cases were not checked.
    unchecked = with_block(
        services, status="not_evaluated", reason=hostile, paired=None, total=None,
        previously_passing_now_excluded=None, items=None,
    )  # fmt: skip
    assert f"(reason: {hostile})." in exclusions_page(unchecked)[1]
    for report in (listed, unchecked):
        tags = Page(results.exclusions(report)).tags
        assert not {tag for tag, _ in tags} & {"script", "img", "a"}
        assert not any(name.startswith("on") for _, attrs in tags for name in attrs)


def test_the_section_sits_between_totals_and_metrics(services: Any) -> None:
    text = render_html(excluding(services, range(2)))
    page = Page(text)
    at = page.order.index("exclusions")
    assert page.order[at - 1 : at + 2] == ["totals", "exclusions", "errors"]
    assert "limitations" not in page.order
    assert not {tag for tag, _ in page.tags} & {"script", "link", "img"}
    assert not any(k in ("src", "href") or k.startswith("on") for _, a in page.tags for k in a)
    assert "default-src 'none'; style-src 'unsafe-inline'" in text
    assert "#exclusions .scroll~.scroll td:first-child" in text  # the list, not the counts


# --- execution errors -------------------------------------------------------------------

SIDES = ["candidate", "baseline"]


def error_tables(report: dict[str, Any]) -> tuple[dict[str, list[list[str]]], str]:
    """Each table's rows without the header, keyed by its second column; and the text."""
    text = results.errors(report)
    found = {}
    for block in re.findall(r"<table>(.*?)</table>", text, re.S):
        rows = [
            [html.unescape(c) for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S)]
            for row in re.findall(r"<tr>(.*?)</tr>", block, re.S)
        ]
        found[rows[0][1]] = rows[1:]
    return found, Page(text).text["errors"]


def failing(services: Any) -> dict[str, Any]:
    """The baseline cannot run one case, the candidate two."""
    tolerant = RegressionPolicy(max_error_rate=0.5)
    found = judge(services, provider(down=[0]), provider(down=[1, 2]), tolerant)
    report: dict[str, Any] = report_of(services, found)
    return report


def with_sides(services: Any, candidate: dict[str, Any], baseline: dict[str, Any]) -> Any:
    report = failing(services)
    report["explanation"]["errors"]["candidate"].update(candidate)
    report["explanation"]["errors"]["baseline"].update(baseline)
    return report


def groups(key: str, names: list[str], per: int = 1) -> list[dict[str, Any]]:
    return [
        {key: name, "total": per, "case_ids": [f"{name}-{n}" for n in range(per)]} for name in names
    ]


def test_both_runs_are_summarised_candidate_first(services: Any) -> None:
    tables, body = error_tables(failing(services))
    assert tables["error information"] == [
        ["candidate", "evaluated", "completed", "20", "2"],
        ["baseline", "evaluated", "completed", "20", "1"],
    ]
    assert tables["cause"] == [
        ["candidate", "provider:server", "2"],
        ["baseline", "provider:server", "1"],
    ]
    assert tables["case ID"] == [
        ["candidate", "c001", "provider:server"],
        ["candidate", "c002", "provider:server"],
        ["baseline", "c000", "provider:server"],
    ]
    assert "No evaluator failures are listed." in body
    assert "A case listed here can also appear under Excluded cases." in body
    assert "recorded cases only" not in body and "No execution errors" not in body


def test_no_errors_is_said_only_of_an_evaluated_zero(services: Any) -> None:
    found = judge(services, provider(), provider())
    tables, body = error_tables(report_of(services, found))
    assert [row[4] for row in tables["error information"]] == ["0", "0"]
    for side in SIDES:
        assert f"No execution errors were recorded for the {side}." in body
    assert "No causes are listed." in body and "cause" not in tables


@pytest.mark.parametrize(
    ("status", "reason", "shown"),
    [
        ("evaluated", None, "evaluated"),
        ("no_applicable_results", None, "no results were recorded"),
        ("unknown", None, "unknown: results not supplied"),
        ("not_evaluated", "not_compared", "not evaluated because no comparison was made"),
        ("not_evaluated", "new_reason", "not evaluated (new_reason)"),
        ("new_status", "new_reason", "new_status (new_reason)"),
        (None, None, "not recorded"),
    ],
)
def test_each_error_status_is_named_and_unknown_is_never_zero(
    services: Any, status: str | None, reason: str | None, shown: str
) -> None:
    empty: dict[str, Any] = {
        "status": status, "reason": reason, "run_status": None, "recorded_cases": None,
        "errored_cases": None, "by_cause": None, "evaluator_failures": None,
    }  # fmt: skip
    if status == "no_applicable_results":
        empty.update(recorded_cases=0, errored_cases=0, by_cause=[], evaluator_failures=[])
    tables, body = error_tables(with_sides(services, empty, empty))
    count = "0" if status == "no_applicable_results" else "not recorded"
    assert tables["error information"] == [
        [side, shown, "not recorded", count, count] for side in SIDES
    ]
    assert "No execution errors were recorded" not in body
    assert "cause" not in tables and "case ID" not in tables
    if count == "not recorded":
        assert "Causes are not available; see the summary above." in body


def test_without_a_comparison_the_baseline_was_not_evaluated(services: Any) -> None:
    run_id = gated(services).candidate_run_id
    tables, _ = error_tables(report_of(services, None, run_id))
    baseline = tables["error information"][1]
    assert baseline[1] == "not evaluated because no comparison was made"
    assert baseline[2:] == ["not recorded"] * 3


@pytest.mark.parametrize("state", ["pending", "running", "failed", "new_state"])
def test_a_run_that_is_not_complete_says_what_the_counts_cover(services: Any, state: str) -> None:
    tables, body = error_tables(with_sides(services, {"run_status": state}, {}))
    assert tables["error information"][0][2] == state
    assert f"The candidate run status is {state}: counts cover the recorded cases only." in body
    assert "The baseline run status" not in body


@pytest.mark.parametrize(
    "change",
    [lambda e: e.pop("errors"), lambda e: e.update(errors=None), lambda e: e.update(errors={})],
    ids=["no block", "null block", "empty block"],
)
def test_a_missing_error_block_is_not_recorded(services: Any, change: Any) -> None:
    report = failing(services)
    change(report["explanation"])
    tables, body = error_tables(report)
    assert tables == {} and "Error information was not recorded." in body


def test_missing_sides_and_fields_are_named(services: Any) -> None:
    report = failing(services)
    del report["explanation"]["errors"]["baseline"]
    candidate = report["explanation"]["errors"]["candidate"]
    del candidate["by_cause"], candidate["evaluator_failures"]
    tables, body = error_tables(report)
    assert tables["error information"][1] == ["baseline", *["not recorded"] * 4]
    assert "The causes for the candidate were not recorded." in body
    assert "The evaluator failures for the candidate were not recorded." in body
    bare = with_sides(services, {"by_cause": [{"cause": None, "total": None}]}, {})
    tables, body = error_tables(bare)
    assert tables["cause"][0] == ["candidate", "not recorded", "not recorded"]
    assert "Case IDs were not recorded for some causes." in body


def test_causes_and_evaluators_keep_their_codes_and_order(services: Any) -> None:
    codes = ["provider:budget_exceeded", "evaluator", "prompt_render", "a_new:code"]
    report = with_sides(
        services,
        {"by_cause": groups("cause", codes, 2), "errored_cases": 8,
         "evaluator_failures": [
             {"evaluator": "z_check", "total": 2, "case_ids": ["x", "y"]},
             {"evaluator": "a_check", "total": 1, "case_ids": ["x"]},
         ]},
        {"by_cause": groups("cause", ["unspecified"])},
    )  # fmt: skip
    tables, body = error_tables(report)
    assert [row[1] for row in tables["cause"]] == [*codes, "unspecified"]
    assert tables["evaluator"] == [["candidate", "z_check", "2"], ["candidate", "a_check", "1"]]
    assert "these counts overlap" in body
    assert [row[1:] for row in tables["case ID"][:2]] == [
        ["provider:budget_exceeded-0", "provider:budget_exceeded"],
        ["provider:budget_exceeded-1", "provider:budget_exceeded"],
    ]
    assert [row[0] for row in tables["case ID"]] == ["candidate"] * 8 + ["baseline"]


def test_a_case_that_failed_two_evaluators_is_listed_once(services: Any) -> None:
    data = dataset(20)
    first, *others = data.cases
    unscorable = data.model_copy(
        update={"cases": (first.model_copy(update={"expected": None}), *others)}
    )
    suite = EvaluationSuite(
        name="s",
        evaluators=(
            EvaluatorSpec(id="second", type="exact_match"),
            EvaluatorSpec(id="first", type="exact_match"),
        ),
    )
    run = services.evaluation.run(unscorable, PROMPT, suite, provider())
    tables, _ = error_tables(report_of(services, None, run.run_id))
    assert tables["evaluator"] == [["candidate", "first", "1"], ["candidate", "second", "1"]]
    assert tables["case ID"] == [["candidate", "c000", "evaluator"]]
    assert tables["error information"][0][4] == "1"


@pytest.mark.parametrize("table_name", ["cause", "evaluator", "case ID"])
@pytest.mark.parametrize(("candidate", "baseline"), [(150, 50), (150, 51), (400, 30)])
def test_each_error_table_has_its_own_shared_cap(
    services: Any, table_name: str, candidate: int, baseline: int
) -> None:
    def side(prefix: str, count: int) -> dict[str, Any]:
        names = [f"{prefix}{count - n:04}" for n in range(count)]  # deliberately descending
        if table_name == "cause":
            return {"by_cause": groups("cause", names), "errored_cases": count}
        if table_name == "evaluator":
            return {"evaluator_failures": groups("evaluator", names)}
        cases = {"cause": "evaluator", "total": count, "case_ids": names}
        return {"by_cause": [cases], "errored_cases": count}

    report = with_sides(services, side("c", candidate), side("b", baseline))
    before = json.dumps(report["explanation"]["errors"])
    tables, body = error_tables(report)
    everything = [f"c{candidate - n:04}" for n in range(candidate)]
    everything += [f"b{baseline - n:04}" for n in range(baseline)]
    assert [row[1] for row in tables[table_name]] == everything[:200]
    more = candidate + baseline - 200
    if more <= 0:
        assert "in the JSON report" not in body
    else:
        assert body.count("in the JSON report") == (2 if table_name == "cause" else 1)
        phrase = "1 more is" if more == 1 else f"{more} more are"
        assert f"{phrase} in the JSON report." in body
    if table_name != "evaluator":
        assert [row[4] for row in tables["error information"]] == [str(candidate), str(baseline)]
    assert json.dumps(report["explanation"]["errors"]) == before


def test_hostile_error_names_stay_text_and_messages_stay_out(services: Any) -> None:
    hostile = "<script>x</script>\"'&<img src=x onerror=y>"
    failure = groups("evaluator", [hostile])
    report = with_sides(
        services,
        {"by_cause": [{"cause": hostile, "total": 1, "case_ids": [hostile]}],
         "evaluator_failures": failure, "status": hostile, "run_status": hostile,
         "message": "SECRET-message", "response": "SECRET-response"},
        {},
    )  # fmt: skip
    report["cases"][1]["error"] = "SECRET-raw-exception"
    tables, body = error_tables(report)
    assert tables["case ID"][0] == ["candidate", hostile, hostile]
    assert tables["evaluator"][0][1] == hostile
    assert tables["error information"][0][1:3] == [hostile, hostile]
    text = results.errors(report)
    assert "SECRET" not in text
    tags = Page(text).tags
    assert not {tag for tag, _ in tags} & {"script", "img", "a"}
    assert not any(name.startswith("on") for _, attrs in tags for name in attrs)


def test_execution_errors_follow_the_excluded_cases(services: Any) -> None:
    report = failing(services)
    text = render_html(report)
    page = Page(text)
    at = page.order.index("errors")
    assert page.order[at - 1 : at + 2] == ["exclusions", "errors", "drift"]
    assert page.order.index("metrics") + 1 == page.order.index("cases")
    assert not {tag for tag, _ in page.tags} & {"script", "link", "img"}
    assert "default-src 'none'; style-src 'unsafe-inline'" in text
    assert "#errors .scroll~.scroll td:nth-child(2)" in text


# --- dataset drift ----------------------------------------------------------------------

DRIFT_LISTS = ["added", "removed", "changed"]
ALL_EMPTY = "The dataset content differs, but no case is listed."
NOT_COUNTED = "Category counts were not recorded."


def cells(chunk: str) -> list[list[str]]:
    """The rows of the tables in a piece of markup, without their header rows."""
    return [
        [html.unescape(c) for c in re.findall(r"<td>(.*?)</td>", row, re.S)]
        for row in re.findall(r"<tr>(.*?)</tr>", chunk, re.S)
        if "<td>" in row
    ]


def drift_parts(report: dict[str, Any]) -> tuple[dict[str, list[list[str]]], str]:
    """Table rows before the first subheading ("") and under each one; and the text."""
    text = results.drift(report)
    head, *chunks = text.split("<h3>")
    found = {"": cells(head)}
    for chunk in chunks:
        title, rest = chunk.split("</h3>", 1)
        found[title] = cells(rest)
    return found, Page(text).text["drift"]


def drifted(services: Any, **changes: Any) -> dict[str, Any]:
    """A real report of a changed dataset (one case added, removed and edited), then overridden."""
    data = dataset(20)
    first, second, *others = data.cases
    edited = second.model_copy(update={"expected": "other"})
    added = first.model_copy(update={"case_id": "extra", "category": "c"})
    after = data.model_copy(update={"cases": (edited, *others, added)})
    found = judge(services, provider(), provider(), data=data, new_data=after)
    report: dict[str, Any] = report_of(services, found)
    report["explanation"]["drift"].update(changes)
    return report


def test_a_changed_dataset_lists_each_kind_of_change(services: Any) -> None:
    parts, body = drift_parts(drifted(services))
    assert "Dataset content differs." in body
    assert parts[""] == [["added", "1"], ["removed", "1"], ["changed", "1"]]
    assert parts["Added cases"] == [["extra"]]
    assert parts["Removed cases"] == [["c000"]]
    assert parts["Changed cases"] == [["c001"]]
    assert parts["Cases per category"] == [["a", "10", "9"], ["b", "10", "10"], ["c", "0", "1"]]
    assert ALL_EMPTY not in body and "in the JSON report" not in body


def test_a_type_only_change_is_not_called_no_change(services: Any) -> None:
    def flagged(value: float) -> DatasetVersion:
        data = dataset(20)
        cases = tuple(
            c.model_copy(update={"inputs": {**c.inputs, "flag": value}}) for c in data.cases
        )
        return DatasetVersion(name=data.name, cases=cases)

    found = judge(services, provider(), provider(), data=flagged(1), new_data=flagged(1.0))
    report = report_of(services, found)
    block = report["explanation"]["drift"]
    assert block["status"] == "changed"
    assert [block[name] for name in DRIFT_LISTS] == [[], [], []]
    parts, body = drift_parts(report)
    assert ALL_EMPTY in body and "Dataset content differs." in body
    assert parts[""] == [[name, "0"] for name in DRIFT_LISTS]
    assert list(parts) == ["", "Cases per category"]
    assert not re.search(r"(?i)no (dataset )?changes|no cases changed|identical", body)


@pytest.mark.parametrize(
    ("status", "sentence"),
    [
        ("unchanged", "The dataset hashes match."),
        ("unknown", "Dataset drift could not be established."),
        (
            "not_compared",
            "No drift was checked: this run was not compared with a baseline.",
        ),
        ("new_status", "Drift status: new_status."),
        (None, "Drift status was not recorded."),
    ],
)
def test_a_status_without_lists_is_one_sentence(
    services: Any, status: str | None, sentence: str
) -> None:
    empty = dict.fromkeys([*DRIFT_LISTS, "category_counts"])
    text = results.drift(drifted(services, status=status, **empty))
    assert text.count("<p>") == 1 and sentence in html.unescape(text)
    assert "<table>" not in text and "<h3>" not in text


def test_the_real_statuses_without_a_change(services: Any) -> None:
    found = judge(services, provider(), provider())
    _, body = drift_parts(report_of(services, found))
    assert "The dataset hashes match." in body
    _, body = drift_parts(report_of(services, None, found.candidate_run_id))
    assert "not compared with a baseline" in body


@pytest.mark.parametrize(
    "change",
    [lambda e: e.pop("drift"), lambda e: e.update(drift=None), lambda e: e.update(drift={})],
    ids=["no block", "null block", "empty block"],
)
def test_a_missing_drift_block_is_not_recorded(services: Any, change: Any) -> None:
    report = drifted(services)
    change(report["explanation"])
    text = results.drift(report)
    assert "Dataset drift was not recorded." in text and "<table>" not in text


@pytest.mark.parametrize("status", ["unchanged", "new_status", None])
def test_stored_lists_are_shown_and_never_set_the_status(services: Any, status: str | None) -> None:
    parts, body = drift_parts(drifted(services, status=status, removed=None, changed=[]))
    assert "Dataset content differs." not in body and ALL_EMPTY not in body
    assert parts["Added cases"] == [["extra"]]
    assert parts[""] == [["added", "1"], ["removed", "not recorded"], ["changed", "0"]]
    assert "No changed cases are listed." in body
    assert "was not recorded." not in body.replace("Drift status was not recorded.", "")


@pytest.mark.parametrize("name", DRIFT_LISTS)
@pytest.mark.parametrize("missing", ["null", "absent"])
def test_an_unrecorded_list_is_not_zero(services: Any, name: str, missing: str) -> None:
    report = drifted(services, added=[], removed=[], changed=[])
    block = report["explanation"]["drift"]
    if missing == "null":
        block[name] = None
    else:
        del block[name]
    parts, body = drift_parts(report)
    assert dict(parts[""])[name] == "not recorded"
    assert f"The list of {name} cases was not recorded." in body
    assert ALL_EMPTY not in body
    for other in set(DRIFT_LISTS) - {name}:
        assert dict(parts[""])[other] == "0" and f"No {other} cases are listed." in body


@pytest.mark.parametrize(
    ("added", "removed", "changed"), [(200, 201, 430), (201, 430, 200), (430, 200, 201)]
)
def test_each_drift_list_has_its_own_cap(
    services: Any, added: int, removed: int, changed: int
) -> None:
    sizes = {"added": added, "removed": removed, "changed": changed}
    # deliberately descending: the page must keep the stored order
    stored = {name: [f"{name}{size - n:04}" for n in range(size)] for name, size in sizes.items()}
    report = drifted(services, **stored)
    before = json.dumps(report["explanation"]["drift"])
    parts, body = drift_parts(report)
    assert parts[""] == [[name, str(size)] for name, size in sizes.items()]
    for name in sizes:
        title = f"{name.capitalize()} cases"
        assert [row[0] for row in parts[title]] == stored[name][:200]
    assert body.count("in the JSON report") == 2
    assert "1 more is in the JSON report." in body
    assert "230 more are in the JSON report." in body
    assert json.dumps(report["explanation"]["drift"]) == before


def counted(services: Any, counts: Any, status: str = "changed") -> tuple[list[list[str]], str]:
    parts, body = drift_parts(drifted(services, status=status, category_counts=counts))
    return parts.get("Cases per category", []), body


def test_a_category_on_one_side_only_is_zero_on_the_other(services: Any) -> None:
    rows, _ = counted(services, {"baseline": {"B": 2, "a": 1}, "candidate": {"a": 3, "c": 4}})
    assert rows == [["B", "2", "0"], ["a", "1", "3"], ["c", "0", "4"]]


@pytest.mark.parametrize("side", ["null", "absent", "empty"])
def test_a_category_map_that_is_not_there_is_not_zero(services: Any, side: str) -> None:
    counts: dict[str, Any] = {"baseline": {"a": 1}}
    if side != "absent":
        counts["candidate"] = None if side == "null" else {}
    rows, _ = counted(services, counts)
    assert rows == [["a", "1", "not recorded"]]


def test_a_null_category_value_is_not_recorded(services: Any) -> None:
    rows, _ = counted(services, {"baseline": {"a": None}, "candidate": {"a": 0}})
    assert rows == [["a", "not recorded", "0"]]


@pytest.mark.parametrize(
    "counts", [None, {}, {"baseline": {}, "candidate": None}], ids=["null", "empty", "no maps"]
)
def test_missing_category_counts_are_said_to_be_missing(services: Any, counts: Any) -> None:
    rows, body = counted(services, counts)
    assert rows == [] and NOT_COUNTED in body


def test_every_category_is_listed(services: Any) -> None:
    names = {f"g{n:04}": 1 for n in range(250)}
    rows, body = counted(services, {"baseline": names, "candidate": names}, status="unchanged")
    assert [row[0] for row in rows] == list(names)
    assert "in the JSON report" not in body


def test_hostile_case_ids_and_categories_stay_text(services: Any) -> None:
    hostile = "<script>x</script>\"'&<img src=x onerror=y>"
    report = drifted(
        services,
        status=hostile,
        added=[hostile],
        category_counts={"baseline": {hostile: 1}, "candidate": {}},
    )
    parts, body = drift_parts(report)
    assert parts["Added cases"] == [[hostile]]
    assert parts["Cases per category"] == [[hostile, "1", "not recorded"]]
    assert f"Drift status: {hostile}." in body
    tags = Page(results.drift(report)).tags
    assert not {tag for tag, _ in tags} & {"script", "img", "a"}
    assert not any(name.startswith("on") for _, attrs in tags for name in attrs)


def test_dataset_drift_follows_the_execution_errors(services: Any) -> None:
    report = drifted(services)
    before = render_json(report)
    text = render_html(report)
    page = Page(text)
    at = page.order.index("drift")
    assert page.order[at - 1 : at + 2] == ["errors", "drift", "metrics"]
    assert "limitations" not in page.order
    assert not {tag for tag, _ in page.tags} & {"script", "link", "img"}
    assert not any(k in ("src", "href") or k.startswith("on") for _, a in page.tags for k in a)
    assert "default-src 'none'; style-src 'unsafe-inline'" in text
    assert "#drift td:first-child{overflow-wrap:anywhere;min-width:10rem}" in text
    assert render_json(report) == before
