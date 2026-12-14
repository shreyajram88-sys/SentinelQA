"""Self-contained HTML report. Every value is escaped; there are no scripts or remote assets."""

from typing import Any

from sentinelqa.reporting import html_results as results
from sentinelqa.reporting import html_sections as sections

_STYLE = """:root{color-scheme:light}
body{font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;color:#1f2933;background:#fff;
margin:0;padding:2rem;overflow-wrap:break-word}
main{max-width:75rem;margin:0 auto}
h1{font-size:1.6rem;line-height:1.25;margin:0 0 1.5rem;color:#102a43}
h2{font-size:1.15rem;line-height:1.3;margin:2.25rem 0 .75rem;padding-bottom:.35rem;
border-bottom:2px solid #d5dce4;color:#102a43;overflow-wrap:anywhere}
h3{font-size:.95rem;margin:1rem 0 .35rem;color:#3e4c59}
p{margin:.5rem 0;max-width:60rem}
ul{margin:.25rem 0;padding-left:1.25rem}
li{margin:.35rem 0;max-width:60rem;overflow-wrap:anywhere}
.scroll{overflow-x:auto;margin:.5rem 0}
table{border-collapse:collapse;font-size:.9rem;line-height:1.4}
th,td{border:1px solid #d5dce4;padding:.45rem .75rem;text-align:left;vertical-align:top}
th{background:#e4eaf1;color:#102a43;font-weight:600}
tr:nth-child(even) td{background:#f7f9fb}
#summary td,#run td{overflow-wrap:anywhere}
#summary td:first-child,#run td:first-child,#overall td:first-child,#gates td:first-child,
#totals td:first-child,#metrics td:first-child{color:#52606d;white-space:nowrap}
#gates table{font-size:.8rem}#gates th,#gates td{padding:.35rem .4rem}
#gates td:last-child{min-width:12rem}
#evaluators td:first-child,#categories td:first-child,#exclusions .scroll~.scroll td:first-child,
#exclusions .scroll~.scroll td:nth-child(2){overflow-wrap:anywhere;min-width:10rem}
#errors .scroll~.scroll td:nth-child(2){overflow-wrap:anywhere;min-width:10rem}
#drift td:first-child{overflow-wrap:anywhere;min-width:10rem}
#run table{width:100%;min-width:34rem}
#cases table{width:100%;min-width:40rem}
.verdict{max-width:none;margin:.5rem 0 1rem;padding:.6rem 1rem;font-size:1.35rem;font-weight:700;
border:1px solid #829ab1;border-left-width:6px;border-radius:4px;background:#f0f4f8}
.verdict-pass{color:#14532d;background:#ecfdf3;border-color:#2f855a}
.verdict-regression{color:#7f1d1d;background:#fef2f2;border-color:#c53030}
.verdict-improvement{color:#0b4251;background:#e6f6f9;border-color:#0e7490}
.verdict-inconclusive{color:#633806;background:#fefbe6;border-color:#b7791f}
@media (max-width:40rem){body{padding:1rem}h1{font-size:1.35rem}th,td{padding:.35rem .5rem}
.verdict{font-size:1.15rem}
#thresholds table,#overall table{font-size:.8rem}
#thresholds th,#thresholds td,#overall th,#overall td{padding:.3rem .35rem}
#errors h2+.scroll table{font-size:.75rem}
#errors h2+.scroll th,#errors h2+.scroll td{padding:.25rem .3rem}}"""
# The order a reader needs: the outcome, why, and then the detail behind it.
_SECTIONS = (
    sections.summary,
    sections.why,
    sections.method,
    sections.run_and_dataset,
    results.thresholds,
    results.overall,
    results.evaluators,
    results.categories,
    results.gates,
    results.run_totals,
    results.exclusions,
    results.errors,
    results.drift,
    sections.run_metrics,
    sections.cases,
)


def render_html(report: dict[str, Any]) -> str:
    title = sections.text(report["run"]["run_id"])
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline'\">",
        f"<title>SentinelQA run {title}</title><style>{_STYLE}</style></head><body>",
        "<main>",
        "<h1>SentinelQA evaluation report</h1>",
        *(build(report) for build in _SECTIONS),
        "</main></body></html>",
    ]
    return "\n".join(parts) + "\n"
