"""The sections of the HTML report that lay out a comparison.

Every figure is one the report already holds, mostly in its explanation. Nothing here tests or
judges, and the report records no pass or fail for a setting, so none is shown.
"""

from decimal import Decimal
from typing import Any

from sentinelqa.reporting.html_sections import (
    Report,
    amount,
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


def categories(report: Report) -> str:
    """The engine's per-category results, in its order. It records no confirmation for them."""
    title = "Category results"
    explanation = report["explanation"]
    block = explanation["categories"]
    if not block["items"]:
        return section("categories", title, paragraph(_no_categories(explanation)))
    single = block["reason"] == "single_category"
    body = [paragraph(_category_note(single))]
    limits = "" if single else _category_limits(explanation.get("thresholds"))
    if limits:
        body.append(paragraph(limits))
    head = (
        "category", "paired cases", "excluded", "baseline", "candidate", "difference",
        "observed change", "p-value", "adjusted p-value", "confirmation",
    )  # fmt: skip
    rows = [_category_row(item, single) for item in block["items"]]
    return section("categories", title, *body, table(head, rows))


def _category_note(single: bool) -> str:
    adjustment = (
        "No category rule or adjustment was applied: there is only one category."
        if single
        else "Adjusted p-values are shared with the evaluators."
    )
    return (
        f"Rates cover cases evaluated in both runs. {adjustment} A category regression requires "
        "a drop beyond the limit as well as the statistical evidence the engine requires, and "
        "the report does not record which category, if any, confirmed one. See Why. "
        "Categories have no confidence intervals."
    )


def _category_limits(thresholds: dict[str, Any] | None) -> str:
    """When a category drop counts, from the stored limits. Empty if any part is not stored."""
    derived = (thresholds or {}).get("derived") or {}
    confirmed = derived.get("category_confirmed_drop")
    unconfirmed = derived.get("category_unconfirmed_drop")
    if confirmed is None or unconfirmed is None:
        return ""
    first = f"A drop beyond {_exact_share(confirmed)} is a regression once confirmed"
    # Equal when one category limit was configured for both, or when the default logic yields
    # equal values, as it does for a pass-rate limit of 10% or more.
    if confirmed == unconfirmed:
        return (
            f"The limit is the same for every category. {first}, and withholds a pass "
            "whatever its p-value."
        )
    level = derived.get("raw_evidence_level")
    if level is None:
        return ""  # without it the sentence would leave a condition out
    return (
        f"The limits are the same for every category. {first}, and already withholds a pass "
        f"if its unadjusted p-value is at or below {level:.12g}. A drop beyond "
        f"{_exact_share(unconfirmed)} withholds a pass whatever its p-value."
    )


def _category_row(item: dict[str, Any], single: bool) -> tuple[str, ...]:
    paired = item["status"] != "no_paired_cases"
    pairs = str(item["pairs"]) if paired else f"{item['pairs']} ({words(item['status'])})"
    difference = item["difference"]
    if difference is None:
        change = "unknown"
    else:
        change = "declined" if difference < 0 else "rose" if difference > 0 else "no change"
    return (
        item["name"],
        pairs,
        str(item["excluded"]),
        _rate(item["baseline_rate"]),
        _rate(item["candidate_rate"]),
        "unknown" if difference is None else signed(difference),
        change,
        _p_value(item["p_value"]),
        "not applied" if single else _p_value(item["adjusted_p_value"]),
        # Never inferred from the verdict or from a reason: the engine records none.
        "not recorded per category",
    )


def _rate(value: float | None) -> str:
    return "unknown" if value is None else percent(value)


def _no_categories(explanation: dict[str, Any]) -> str:
    block = explanation["categories"]
    if block["reason"] == "not_compared":
        return "No categories were compared: this run was not compared with a baseline."
    if block["reason"] == "comparison_stopped":
        classification = explanation["classification"]
        named = words(classification) if classification else "unknown"
        return f"No categories were compared (classification: {named}). See Why."
    if block["status"] == "unknown":
        return "Category results were not recorded."
    return "No category results are recorded."


_GATE_METRICS = {"latency_ms": "latency", "total_tokens": "total tokens", "cost_usd": "cost (USD)"}


def gates(report: Report) -> str:
    """The stored results of the latency, token and cost gates. Nothing is recalculated."""
    title = "Measurement gates"
    block = report["explanation"].get("measurements") or {}
    status, found = block.get("status"), block.get("gates")
    body = [paragraph(_gate_status(status, block.get("reason"), found))]
    if status != "not_configured" and not (status == "unknown" and found is None):
        if found is None:
            body.append(paragraph("No gate list is recorded."))
        elif not found:
            body.append(paragraph("No gates are listed."))
    if found:
        body += [paragraph(note) for note in _gate_notes(len(found))]
        head = (
            "metric", "status", "outcome", "increase", "allowed increase",
            "confidence interval", "usable pairs", "required pairs", "unusable cases",
            "statistic", "resamples", "seed", "detail",
        )  # fmt: skip
        ordered = sorted(found, key=lambda gate: str(gate.get("metric")))
        body.append(table(head, [_gate_row(gate) for gate in ordered]))
    return section("gates", title, *body)


def _gate_status(status: str | None, reason: str | None, found: list[Any] | None) -> str:
    """Why there are or are not results. A status this page does not know is named as it is."""
    if status is None:
        return "Measurement results were not recorded."
    if status == "not_configured":
        return "No measurement gates were configured."
    if status == "not_evaluated":
        if reason == "not_compared":
            return "Gates were not evaluated: this run was not compared with a baseline."
        if reason == "comparison_stopped":
            return "Gates were not evaluated: the comparison stopped before they ran. See Why."
        named = f" (reason: {words(reason)})" if reason else ""
        return f"Gates were not evaluated{named}."
    if status == "unknown":
        if found is None:
            return "Whether gates were configured is unknown."
        return "Gate results were not recorded."
    if status == "no_applicable_results":
        return "The gates ran, but none produced a number."
    if status == "evaluated":
        return "Gates were evaluated."
    return f"Gate status: {words(status)}."


def _gate_notes(configured: int) -> tuple[str, str, str]:
    return (
        "Gates use bootstrap intervals on cases measured in both runs. Lower is better.",
        "A gate reports a regression only if the increase exceeds its limit and the whole "
        "interval lies above zero. A gate can pass although its interval reaches beyond the "
        "limit; its detail says so. An inconclusive gate withholds a pass; it is not a "
        "confirmed regression.",
        f"Confidence is adjusted for the number of configured gates ({configured} here), and "
        "each computed interval is shown with its own: for example, at a 95% overall target, three "
        "gates use 98.33% each.",
    )


def _gate_row(gate: dict[str, Any]) -> tuple[str, ...]:
    status = gate.get("status")
    # Why a value is absent depends on what happened to the gate.
    unmeasured = {
        "no_measurement": "not measured", "not_evaluated": "not measured", "unknown": "unknown",
    }.get(str(status), "not recorded")  # fmt: skip
    outcome = gate.get("outcome")
    if outcome is None:
        absent = {"not_evaluated": "not evaluated", "unknown": "unknown"}
        outcome = absent.get(str(status), "not recorded")
    metric = str(gate.get("metric"))
    limit, increase = gate.get("limit"), gate.get("increase")
    if limit is None:
        allowed = "not recorded"
    else:
        allowed = f"{'+' if limit >= 0 else ''}{_exact_share(limit)}"
    statistic = gate.get("statistic")
    return (
        _GATE_METRICS.get(metric, metric),
        words(status) if status else "unknown",
        words(outcome),
        unmeasured if increase is None else signed(increase),
        allowed,
        _gate_interval(gate.get("interval"), unmeasured),
        _recorded(gate.get("pairs")),
        _recorded(gate.get("required_pairs")),
        _recorded(gate.get("unusable_cases")),
        words(statistic) if statistic else "not recorded",
        _recorded(gate.get("resamples")),
        _recorded(gate.get("seed")),
        _recorded(gate.get("detail")),
    )


def _gate_interval(interval: dict[str, Any] | None, unmeasured: str) -> str:
    if interval is None:
        return unmeasured
    low, high = interval.get("low"), interval.get("high")
    if low is None or high is None:
        return "not recorded"
    notes = []
    if interval.get("confidence") is not None:
        notes.append(f"{interval['confidence'] * 100:.4g}%")
    if interval.get("method"):
        notes.append(words(interval["method"]))
    suffix = f" ({', '.join(notes)})" if notes else ""
    return f"{signed(low)} to {signed(high)}{suffix}"


def _recorded(value: object) -> str:
    return "not recorded" if value is None else str(value)


# Each run total: its row, the row for its basis, the group and the key that holds the value.
_RUN_TOTALS = (
    ("mean latency", "latency basis", "latency", "mean_ms"),
    ("total tokens", "token basis", "tokens", "total"),
    ("estimated cost (USD)", "cost basis", "cost", "estimated_usd"),
)
_BASES = {
    "uncached_successful_calls": "successful calls not answered by the cache",
    "successful_calls_including_cache_hits": "successful calls, cache hits included",
}
_NO_VALUE = {
    "not_stored": "no value recorded",
    "not_compared": "not compared",
    "run_not_supplied": "run record not supplied",
    "not_measured": "not measured",
    "unknown_for_some_calls": "unknown: some successful calls did not report it",
}
_QUALIFIED = {
    "results_not_supplied": "kept, not checked: results not supplied",
    "results_incomplete": "kept, not checked: results incomplete",
    "cache_hits_present": "coverage unknown: cache hits present",
}


def run_totals(report: Report) -> str:
    """What each whole run stored. No difference between the runs is worked out."""
    title = "Run totals"
    explanation = report["explanation"]
    totals = (explanation.get("measurements") or {}).get("run_totals")
    if not totals:
        return section("totals", title, paragraph("Run totals were not recorded."))
    compared = bool(explanation.get("compared"))
    sides = ("candidate", "baseline") if compared else ("candidate",)
    runs = [totals.get(side) or {} for side in sides]
    rows: list[tuple[str, ...]] = []
    for label, basis_label, group, key in _RUN_TOTALS:
        entries = [run.get(group) or {} for run in runs]
        rows.append((label, *(_stored_total(entry, key, group) for entry in entries)))
        rows.append((basis_label, *(_basis(entry, key) for entry in entries)))
    note = (
        "Whole-run stored totals, not the gates' paired values. Tokens include a cache hit's "
        "original count; a cache hit costs 0."
    )
    closing = (
        _comparability(totals.get("latency_comparable"))
        if compared
        else "There is no baseline to compare with."
    )
    return section(
        "totals", title, paragraph(note), table(("measure", *sides), rows), paragraph(closing)
    )


def _in_full(value: int | float) -> str:
    """Every digit of the stored number, grouped, without scientific notation.

    The digits are the shortest that identify the stored float, so binary artefacts such as
    0.30000000000000004 are shown rather than rounded away.
    """
    number = Decimal(repr(value))
    if number == 0:
        return "0"
    return format(number, ",f").removesuffix(".0")


def _stored_total(entry: dict[str, Any], key: str, group: str) -> str:
    """One stored value with what limits it, or why there is none. Never a made-up zero."""
    value, reason = entry.get(key), entry.get("reason")
    if value is None:
        if not reason:
            return "not recorded"
        return _NO_VALUE.get(reason, f"unknown ({words(reason)})")
    shown = amount(float(value), "ms") if group == "latency" else _in_full(value)
    return f"{shown} ({_QUALIFIED.get(reason, words(reason))})" if reason else shown


def _basis(entry: dict[str, Any], key: str) -> str:
    # A basis beside no value would describe nothing. An entry without the key records neither.
    if key not in entry:
        return "not recorded"
    if entry[key] is None:
        return "not applicable"
    basis = entry.get("basis")
    return _BASES.get(basis, words(basis)) if basis else "not recorded"


def _comparability(flag: bool | None) -> str:
    if flag is None:
        return "Whether latency was measured the same way is not recorded."
    if flag:
        return (
            "Latency was measured the same way in both runs. That alone does not make them "
            "comparable."
        )
    return "It is not established that latency was measured the same way in both runs."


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
