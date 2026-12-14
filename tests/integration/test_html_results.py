"""The comparison sections of the HTML report repeat what the explanation holds."""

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
    assert page.order[at - 1 : at + 2] == ["gates", "totals", "metrics"]
    assert page.table("totals")["estimated cost (USD)"][0] == "1,234,567.5"
    assert page.table("metrics")["estimated_cost_usd"] == ["1.23457e+06 USD"]  # as before
    assert not {tag for tag, _ in page.tags} & {"script", "link", "img"}
    assert "default-src 'none'; style-src 'unsafe-inline'" in text
    assert "#totals td:first-child" in text
