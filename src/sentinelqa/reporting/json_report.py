"""Build and serialize the report document. HTML is rendered from the same data."""

import json
from typing import Any

from sentinelqa.domain.evaluation import Comparison
from sentinelqa.domain.runs import CaseResult, RunRecord
from sentinelqa.reporting.explanation import build_explanation

SCHEMA_VERSION = 1
METHOD_NOTE = (
    "Verdicts are threshold-based and confirmed with exact McNemar tests on paired cases. "
    "Where they were computed, confidence intervals for the pass rate and evaluators are shown "
    "in the HTML report and recorded in the JSON report, under explanation. "
    "Categories have no intervals."
)


def build_report(
    run: RunRecord,
    results: list[CaseResult],
    comparison: Comparison | None = None,
    baseline: RunRecord | None = None,
    baseline_results: list[CaseResult] | None = None,
) -> dict[str, Any]:
    """Case inputs and expected values are left out: they may be sensitive.

    Response text and detail appear only if they were stored.
    """
    return {
        "schema_version": SCHEMA_VERSION,
        "method_note": METHOD_NOTE,
        "run": run.model_dump(mode="json"),
        "cases": [_case(result) for result in results],
        # The comparison keeps its original shape; `analysis` is presented in `explanation`.
        "comparison": (
            comparison.model_dump(mode="json", exclude={"analysis"}) if comparison else None
        ),
        "baseline": baseline.model_dump(mode="json") if baseline else None,
        "explanation": build_explanation(
            comparison,
            run=run,
            baseline=baseline,
            results=results,
            baseline_results=baseline_results,
        ),
    }


def _case(result: CaseResult) -> dict[str, Any]:
    generation = result.generation
    case: dict[str, Any] = {
        "case_id": result.case_id,
        "category": result.category,
        "status": result.status.value,
        "error_category": result.error_category,
        "error": generation.error.message if generation.error else None,
        "output_sha256": result.output_sha256,
        "latency_ms": generation.latency_ms,
        "cached": generation.cached,
        # A failed call, a cache hit or a zero says nothing about how fast the model was.
        "measured_latency_ms": (
            generation.latency_ms
            if generation.error is None and not generation.cached and generation.latency_ms > 0
            else None
        ),
        "tokens": generation.usage.total_tokens if generation.usage else None,
        "scores": [
            {
                "evaluator": score.evaluator.evaluator_id,
                "passed": score.passed,
                "reason": score.reason,
                **({"detail": score.detail} if score.detail else {}),
            }
            for score in result.scores
        ],
    }
    if generation.text:
        case["response"] = generation.text
    return case


def render_json(report: dict[str, Any]) -> str:
    # NaN and Infinity are not JSON; refuse to write them.
    return json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
