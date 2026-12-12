"""Build and serialize the report document. HTML is rendered from the same data."""

import json
from pathlib import Path
from typing import Any

from sentinelqa.domain.evaluation import Comparison
from sentinelqa.domain.runs import CaseResult, RunRecord

SCHEMA_VERSION = 1
METHOD_NOTE = (
    "Verdicts are threshold-based and confirmed with exact McNemar tests on paired cases. "
    "Confidence intervals are not shown in this report."
)


def build_report(
    run: RunRecord,
    results: list[CaseResult],
    comparison: Comparison | None = None,
    baseline: RunRecord | None = None,
) -> dict[str, Any]:
    """Case inputs and expected values are left out: they may be sensitive.

    Response text and detail appear only if they were stored.
    """
    return {
        "schema_version": SCHEMA_VERSION,
        "method_note": METHOD_NOTE,
        "run": run.model_dump(mode="json"),
        "cases": [_case(result) for result in results],
        # `analysis` is left out so the report format does not change yet.
        "comparison": (
            comparison.model_dump(mode="json", exclude={"analysis"}) if comparison else None
        ),
        "baseline": baseline.model_dump(mode="json") if baseline else None,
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


def write_json(report: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
