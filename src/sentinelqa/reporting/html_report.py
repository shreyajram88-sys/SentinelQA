"""Self-contained HTML report. Every value is escaped; there are no scripts or remote assets."""

from html import escape
from pathlib import Path
from typing import Any

_STYLE = """body{font:14px system-ui,sans-serif;margin:2rem;max-width:70rem}
table{border-collapse:collapse;margin:.5rem 0 1.5rem}
td,th{border:1px solid #ccc;padding:.3rem .6rem;text-align:left;vertical-align:top}
.verdict{font-size:1.4rem;font-weight:700}"""


def render_html(report: dict[str, Any]) -> str:
    run, comparison = report["run"], report["comparison"]
    config, metrics = run["config"], run["metrics"] or {}
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline'\">",
        f"<title>SentinelQA run {_text(run['run_id'])}</title><style>{_STYLE}</style></head><body>",
        "<h1>SentinelQA evaluation report</h1>",
    ]
    if comparison:
        parts += [
            f'<p class="verdict">Verdict: {_text(comparison["verdict"].upper())}</p>',
            "<ul>" + "".join(f"<li>{_text(r)}</li>" for r in comparison["reasons"]) + "</ul>",
        ]
    parts.append(f"<p>{_text(report['method_note'])}</p>")
    keys = (
        "dataset_name", "dataset_version", "dataset_hash", "prompt_name", "prompt_version",
        "prompt_hash", "suite_name", "provider", "model", "seed", "git_commit",
    )  # fmt: skip
    info = [("run_id", run["run_id"]), ("created_at", run["created_at"])]
    info += [(key, config[key]) for key in keys]
    evaluators = ", ".join(f"{e['evaluator_id']} ({e['version']})" for e in config["evaluators"])
    info.append(("evaluators", evaluators))
    parts += ["<h2>Run</h2>", _table(("field", "value"), info)]
    parts += ["<h2>Metrics</h2>", _table(("metric", "value"), metrics.items())]
    if comparison and comparison["deltas"]:
        rows = [
            (d["metric"], f"{d['baseline']:.1%}", f"{d['candidate']:.1%}", f"{d['delta']:+.1%}",
             f"{d['allowed_drop']:.1%}", "yes" if d["regressed"] else "no")
            for d in comparison["deltas"]
        ]  # fmt: skip
        head = ("metric", "baseline", "candidate", "difference", "allowed drop", "regressed")
        parts += [f"<h2>Against baseline {_text(comparison['baseline_name'])}</h2>"]
        parts += [_table(head, rows)]
    cases = [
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
    parts += ["<h2>Cases</h2>", _table(columns, cases), "</body></html>"]
    return "\n".join(parts) + "\n"


def write_html(report: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_html(report), encoding="utf-8")


def _text(value: object) -> str:
    return escape("" if value is None else str(value))


def _table(head: tuple[str, ...], rows: Any) -> str:
    header = "".join(f"<th>{_text(cell)}</th>" for cell in head)
    body = "".join(
        "<tr>" + "".join(f"<td>{_text(cell)}</td>" for cell in row) + "</tr>" for row in rows
    )
    return f"<table><tr>{header}</tr>{body}</table>"
