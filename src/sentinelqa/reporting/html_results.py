"""The sections of the HTML report that lay out a comparison.

Every figure is one the report already holds, mostly in its explanation. Nothing here tests or
judges, and the report records no pass or fail for a setting, so none is shown.
"""

from typing import Any

from sentinelqa.reporting.html_sections import (
    Report,
    paragraph,
    percent,
    section,
    signed,
    table,
    text,
    words,
)

# Settings that are shares of cases or of a rate. Others are shown as they are.
_SHARES = {
    "max_pass_rate_drop", "max_metric_drop", "min_improvement", "max_error_rate",
    "category_max_drop", "max_unevaluated_passing_rate", "max_newly_failing_rate",
}  # fmt: skip


def thresholds(report: Report) -> str:
    """The settings recorded for the comparison and the limits derived from them."""
    explanation = report["explanation"]
    found = explanation["thresholds"]
    title = "Thresholds"
    if found is None:
        note = "No thresholds were applied: this run was not compared with a baseline."
        return section("thresholds", title, paragraph(note))
    note = "These are settings, not outcomes: no pass or fail is recorded per setting."
    body = [paragraph(note)]
    if not explanation["metrics_evaluated"]:
        stopped = "The comparison stopped before any rate was tested. See Why."
        body.append(paragraph(stopped))
    settings = [
        (name, _setting(name, entry["value"]), _source(entry["equals_default"]))
        for name, entry in found["policy"].items()
    ]
    body.append(table(("setting", "value", "compared with the default at report time"), settings))
    body.append(f"<h3>{text('Limits derived from the settings')}</h3>")
    body.append(table(("limit used by the tests", "value"), _derived(explanation)))
    return section("thresholds", title, *body)


def _source(equals_default: bool) -> str:
    return "default" if equals_default else "changed"


def _exact_share(value: float) -> str:
    # A setting is shown as written: rounding it could turn a small limit into none.
    return f"{value * 100:.12g}%"


def _setting(name: str, value: Any) -> str:
    if value is None:
        return "not set"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if name == "metric_max_drop":
        return ", ".join(f"{k}: {_exact_share(v)}" for k, v in value.items()) or "none"
    if name == "max_relative_increase":
        return ", ".join(f"{k}: +{_exact_share(v)}" for k, v in value.items()) or "none"
    if name in _SHARES:
        return _exact_share(value)
    return str(value)


def _derived(explanation: dict[str, Any]) -> list[tuple[str, str]]:
    derived = explanation["thresholds"]["derived"]
    applied = derived["category_rules_applied"]
    if applied is None:
        unknown = explanation["categories"]["status"] == "unknown"
        rules = "unknown" if unknown else "not reached"
    else:
        rules = "yes" if applied else "no: a single category"
    return [
        ("significance level", f"{derived['significance_level']:.12g}"),
        ("confidence of intervals", _exact_share(derived["interval_confidence"])),
        ("unadjusted p-value that withholds a pass", f"{derived['raw_evidence_level']:.12g}"),
        ("category drop that counts once confirmed",
         _exact_share(derived["category_confirmed_drop"])),
        ("category drop that blocks unconfirmed",
         _exact_share(derived["category_unconfirmed_drop"])),
        ("category rules applied", rules),
    ]  # fmt: skip


def overall(report: Report) -> str:
    """The pass rate over paired cases: the primary comparison."""
    title = "Overall comparison"
    explanation = report["explanation"]
    metric = next((m for m in explanation["metrics"] if m["kind"] == "overall"), None)
    if metric is None:
        return section("overall", title, paragraph(_no_rates(explanation)))
    verdict = explanation["verdict"]
    rows = [
        ("verdict of the comparison", verdict.upper()),
        ("paired cases", _pairs(metric)),
        ("baseline pass rate", percent(metric["baseline_rate"])),
        ("candidate pass rate", percent(metric["candidate_rate"])),
        ("difference", signed(metric["difference"])),
        ("allowed drop", _exact_share(metric["allowed_drop"])),
        ("result", _result(metric)),
        ("p-value", _p_value(metric["p_value"])),
        ("confidence interval", _interval(metric["interval"])),
        ("worst-case difference", _worst_case(metric["worst_case_difference"])),
        ("unevaluated passing cases allowed", _exact_share(metric["unevaluated_limit"])),
    ]
    note = (
        "Rates cover cases evaluated in both runs. The worst case fills each unknown result "
        "against the candidate."
    )
    return section("overall", title, paragraph(note), table(("measure", "value"), rows))


def evaluators(report: Report) -> str:
    """One row for each evaluator the engine compared."""
    title = "Evaluator results"
    explanation = report["explanation"]
    metrics = [m for m in explanation["metrics"] if m["kind"] == "evaluator"]
    if not metrics:
        compared = bool(explanation["metrics"])
        note = "No evaluator rates were recorded." if compared else _no_rates(explanation)
        return section("evaluators", title, paragraph(note))
    # The stored version names both the type and its version; it is shown as stored.
    versions = {e["evaluator_id"]: e["version"] for e in report["run"]["config"]["evaluators"]}
    rows = [
        (
            m["name"],
            versions.get(m["name"], "not recorded"),
            _pairs(m),
            percent(m["baseline_rate"]),
            percent(m["candidate_rate"]),
            signed(m["difference"]),
            _exact_share(m["allowed_drop"]),
            _result(m),
            _p_value(m["p_value"]),
            _p_value(m["adjusted_p_value"]),
            _interval(m["interval"]),
            _recorded_difference(m["worst_case_difference"]),
        )
        for m in metrics
    ]
    head = (
        "evaluator", "type/version", "paired cases", "baseline", "candidate", "difference",
        "allowed drop", "result", "p-value", "adjusted p-value", "confidence interval",
        "worst-case difference",
    )  # fmt: skip
    note = (
        "Evaluator p-values are adjusted together, with those of categories when there are "
        "several. A regression also requires the observed drop to exceed the allowed drop. "
        "The intervals are not adjusted: one that excludes zero does not by itself confirm a drop."
    )
    return section("evaluators", title, paragraph(note), table(head, rows))


def _no_rates(explanation: dict[str, Any]) -> str:
    if not explanation["compared"]:
        return "No rates were compared: this run was not compared with a baseline."
    classification = explanation["classification"]
    named = words(classification) if classification else "unknown"
    return f"No rates were compared (classification: {named}). See Why."


def _result(metric: dict[str, Any]) -> str:
    """The engine's flag, and otherwise only which way the number moved."""
    if metric["confirmed_regression"]:
        return "confirmed regression"
    if metric["observed_decline"]:
        return "declined, not a confirmed regression"
    return "no decline observed"


def _pairs(metric: dict[str, Any]) -> str:
    return "unknown" if metric["pairs"] is None else str(metric["pairs"])


def _p_value(value: float | None) -> str:
    return "not tested" if value is None else f"{value:.3g}"


def _interval(interval: dict[str, Any] | None) -> str:
    if interval is None:
        return "not computed"
    bounds = f"{signed(interval['low'])} to {signed(interval['high'])}"
    return f"{bounds} ({_exact_share(interval['confidence'])}, {interval['method']})"


def _recorded_difference(value: float | None) -> str:
    return "not recorded" if value is None else signed(value)


def _worst_case(value: float | None) -> str:
    return "not computed" if value is None else signed(value)
