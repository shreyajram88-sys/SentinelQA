"""The sections of the HTML report, each a pure function of the report dictionary.

Nothing here evaluates or decides. A value the report does not hold is named as unknown, not
measured or not evaluated, never shown as a zero or an empty cell. All text goes through `text`.
"""

from collections.abc import Iterable, Sequence
from html import escape
from typing import Any

Report = dict[str, Any]
_CONFIG = (
    "dataset_name", "dataset_version", "dataset_hash", "prompt_name", "prompt_version",
    "prompt_hash", "suite_name", "provider", "model", "seed", "git_commit",
)  # fmt: skip
_RATES = ("pass_rate", "error_rate")
# A run metric, and where the explanation says how far its stored value can be relied on.
_TOTALS = {
    "mean_latency_ms": ("latency", "mean_ms", "ms"),
    "total_tokens": ("tokens", "total", ""),
    "estimated_cost_usd": ("cost", "estimated_usd", "USD"),
}
_REASONS = {
    "unknown_for_some_calls": "some calls did not report it",
    "cache_hits_present": "basis unknown: cache hits present",
}


# --- formatting --------------------------------------------------------------------


def text(value: object) -> str:
    return escape("" if value is None else str(value))


def table(head: tuple[str, ...], rows: Iterable[Sequence[object]]) -> str:
    """A table that scrolls sideways instead of widening the page."""
    header = "".join(f'<th scope="col">{text(cell)}</th>' for cell in head)
    body = "".join(
        "<tr>" + "".join(f"<td>{text(cell)}</td>" for cell in row) + "</tr>" for row in rows
    )
    return f'<div class="scroll"><table><tr>{header}</tr>{body}</table></div>'


def section(name: str, title: str, *body: str) -> str:
    return "\n".join([f'<section id="{name}">', f"<h2>{text(title)}</h2>", *body, "</section>"])


def paragraph(value: object) -> str:
    return f"<p>{text(value)}</p>"


def words(code: str) -> str:
    """A report code such as `invalid_comparison`, as words."""
    return code.replace("_", " ")


def percent(value: float) -> str:
    # Rounding must not turn a few failures into none, or nearly all into all.
    if 0 < value < 0.001:
        return "<0.1%"
    if 0.999 < value < 1:
        return ">99.9%"
    return f"{value:.1%}"


def amount(value: float | int, unit: str) -> str:
    if isinstance(value, int) or value == 0:
        shown = str(int(value))
    else:
        # A small amount keeps its digits rather than rounding to zero.
        shown = f"{value:,.1f}" if unit == "ms" and value >= 0.1 else f"{value:g}"
    return f"{shown} {unit}".strip()


def counted(value: int | None, block: dict[str, Any]) -> str:
    """A count, or why there is none. A count that was never made is not zero."""
    if value is not None:
        return str(value)
    shown = words(block["status"])
    return f"{shown} ({words(block['reason'])})" if block["reason"] else shown


def _why_missing(reason: str) -> str:
    return _REASONS.get(reason, words(reason))


def _total(value: float | None, entry: dict[str, Any], unit: str) -> str:
    reason = entry["reason"]
    if value is None:
        if reason == "not_measured":
            return "not measured"
        return f"unknown ({_why_missing(reason)})" if reason else "unknown"
    shown = amount(value, unit)
    return f"{shown} ({_why_missing(reason)})" if reason else shown


# --- sections ----------------------------------------------------------------------


def summary(report: Report) -> str:
    run, comparison = report["run"], report["comparison"]
    explanation = report["explanation"]
    exclusions, errors = explanation["exclusions"], explanation["errors"]
    candidate = errors["candidate"]
    verdict = explanation["verdict"]
    head, rows = [], []
    if verdict:
        style = f"verdict verdict-{text(verdict)}"  # colours only; the word says it
        head.append(f'<p class="{style}">Verdict: {text(verdict.upper())}</p>')
        rows.append(("verdict", verdict.upper()))
        classification = explanation["classification"]
        rows.append(("classification", words(classification) if classification else "unknown"))
    else:
        rows.append(("verdict", "none: not compared with a baseline"))
    if comparison:
        name, run_id = comparison["baseline_name"], comparison["baseline_run_id"]
        rows.append(("baseline", f"{name} (run {run_id})"))
    rows.append(("candidate", f"run {run['run_id']} ({run['status']})"))
    rows.append(("recorded cases", counted(candidate["recorded_cases"], candidate)))
    rows.append(("paired cases", counted(exclusions["paired"], exclusions)))
    rows.append(("excluded cases", counted(exclusions["total"], exclusions)))
    for side in ("candidate", "baseline"):
        block = errors[side]
        rows.append((f"errored cases ({side})", counted(block["errored_cases"], block)))
    # The engine lists changes only once it has paired the cases.
    for label, key in (("newly failing", "newly_failing"), ("newly passing", "newly_passing")):
        paired = exclusions["status"] == "evaluated"
        rows.append((label, counted(len(comparison[key]) if paired else None, exclusions)))
    return section("summary", "Summary", *head, table(("item", "value"), rows))


def why(report: Report) -> str:
    """The engine's causes and sentences: what decided the verdict, then what to watch."""
    explanation = report["explanation"]
    if not explanation["compared"]:
        note = "This run was not compared with a baseline, so there is no verdict to explain."
        return section("why", "Why", paragraph(note))
    reasons = explanation["reasons"]
    groups = (
        ("Causes", [cause["label"] for cause in explanation["causes"]]),
        ("Reasons", [r["text"] for r in reasons if not r["is_warning"]]),
        ("Warnings", [r["text"] for r in reasons if r["is_warning"]]),
    )
    body = [
        f"<h3>{title}</h3>\n<ul>" + "".join(f"<li>{text(item)}</li>" for item in items) + "</ul>"
        for title, items in groups
        if items
    ]
    return section("why", "Why", *(body or [paragraph("No reasons were recorded.")]))


def method(report: Report) -> str:
    return section("method", "Method", paragraph(report["method_note"]))


def run_and_dataset(report: Report) -> str:
    runs = [("candidate", report["run"])]
    if report["baseline"]:
        runs.append(("baseline", report["baseline"]))
    fields = ["run_id", "status", "created_at", "completed_at", *_CONFIG, "evaluators"]
    columns = [_run_values(run) for _, run in runs]
    rows = [(name, *(values[name] for values in columns)) for name in fields]
    return section("run", "Run and dataset", table(("field", *(n for n, _ in runs)), rows))


def _run_values(run: dict[str, Any]) -> dict[str, object]:
    config = run["config"]
    values = {key: run[key] for key in ("run_id", "status", "created_at", "completed_at")}
    values |= {key: config[key] for key in _CONFIG}
    values["evaluators"] = ", ".join(
        f"{e['evaluator_id']} ({e['version']})" for e in config["evaluators"]
    )
    return {k: "not recorded" if v is None or v == "" else v for k, v in values.items()}


def run_metrics(report: Report) -> str:
    """What the candidate run stored about itself, one value to a row."""
    run = report["run"]
    title = "Run metrics (candidate, whole run)"
    if not run["metrics"]:
        note = f"No metrics were stored for this run (status: {run['status']})."
        return section("metrics", title, paragraph(note))
    totals = report["explanation"]["measurements"]["run_totals"]["candidate"]
    rows: list[tuple[str, str]] = []
    for name, value in run["metrics"].items():
        if name == "evaluator_pass_rates":
            rows += [
                (f"evaluator pass rate: {evaluator}", "unknown" if r is None else percent(r))
                for evaluator, r in value.items()
            ]
        elif name in _TOTALS:
            group, key, unit = _TOTALS[name]
            rows.append((name, _total(totals[group][key], totals[group], unit)))
        elif value is None:
            rows.append((name, "unknown"))
        else:
            rows.append((name, percent(value) if name in _RATES else str(value)))
    return section("metrics", title, table(("metric", "value"), rows))


def comparison_rates(report: Report) -> str:
    comparison = report["comparison"]
    if not comparison:
        return section("comparison", "Against baseline", paragraph("No baseline comparison."))
    title = f"Against baseline {comparison['baseline_name']}"
    if not comparison["deltas"]:
        return section("comparison", title, paragraph("No rates were compared."))
    rows = [
        (d["metric"], percent(d["baseline"]), percent(d["candidate"]), f"{d['delta']:+.1%}",
         percent(d["allowed_drop"]), "yes" if d["regressed"] else "no")
        for d in comparison["deltas"]
    ]  # fmt: skip
    head = ("metric", "baseline", "candidate", "difference", "allowed drop", "regressed")
    return section("comparison", title, table(head, rows))


def cases(report: Report) -> str:
    rows = [
        (
            case["case_id"],
            case["category"],
            case["status"],
            "; ".join(f"{s['evaluator']}: {s['reason']}" for s in case["scores"] if not s["passed"])
            or case["error"]
            or "",
            case.get("response", "(not stored)"),
        )
        for case in report["cases"]
    ]
    columns = ("case", "category", "status", "failures", "response")
    return section("cases", "Cases", table(columns, rows))
