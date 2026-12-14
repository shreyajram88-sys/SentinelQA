"""The sections of the HTML report that lay out a comparison, from the explanation alone.

Nothing here tests or judges. The report records no pass or fail for a setting, so none is shown.
"""

from typing import Any

from sentinelqa.reporting.html_sections import Report, paragraph, section, table, text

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
