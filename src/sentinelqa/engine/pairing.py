"""Match baseline and candidate results by case id. Nothing is dropped without a record."""

from collections.abc import Mapping, Sequence
from typing import Literal

from sentinelqa.core.exceptions import ConflictError
from sentinelqa.domain.runs import CaseResult
from sentinelqa.domain.statistics import (
    CaseMatching,
    CasePair,
    Exclusion,
    MeasurementExclusion,
    Metric,
    Observation,
    PairedBinaryTable,
    PairedMeasurements,
    PairedOutcomes,
)


def match_cases(
    baseline: Sequence[CaseResult],
    candidate: Sequence[CaseResult],
    *,
    expected: Mapping[str, str] | None = None,
) -> CaseMatching:
    """Pair results by `case_id`.

    `expected` maps the dataset's case ids to categories. With it, a case that neither run
    recorded is still listed, and a result for a case outside the dataset is rejected.
    """
    old, new = _index(baseline, "baseline"), _index(candidate, "candidate")
    ids = old.keys() | new.keys()
    if expected is not None:
        unexpected = ids - expected.keys()
        if unexpected:
            raise ConflictError(f"results for cases outside the dataset: {sorted(unexpected)[:5]}")
        ids = set(expected)

    cases = []
    for case_id in sorted(ids):
        sides = [r for r in (old.get(case_id), new.get(case_id)) if r is not None]
        categories = {result.category for result in sides}
        if expected is not None:
            categories.add(expected[case_id])
        if len(categories) > 1:
            raise ConflictError(f"case {case_id} has conflicting categories")
        cases.append(
            CasePair(
                case_id=case_id,
                category=categories.pop(),
                baseline=old.get(case_id),
                candidate=new.get(case_id),
            )
        )
    return CaseMatching(cases=tuple(cases))


def _index(results: Sequence[CaseResult], side: str) -> dict[str, CaseResult]:
    indexed = {result.case_id: result for result in results}
    if len(indexed) != len(results):
        raise ConflictError(f"{side} results repeat a case id")
    return indexed


def paired_outcomes(
    matching: CaseMatching, *, evaluator_id: str | None = None, category: str | None = None
) -> PairedOutcomes:
    """Build the pass/fail table for whole cases, or for one evaluator and/or category."""
    counts = dict.fromkeys(PairedBinaryTable.model_fields, 0)
    excluded = []
    cells = {
        (Observation.PASSED, Observation.PASSED): "both_pass",
        (Observation.PASSED, Observation.FAILED): "baseline_only_pass",
        (Observation.FAILED, Observation.PASSED): "candidate_only_pass",
        (Observation.FAILED, Observation.FAILED): "both_fail",
    }
    for case in matching.cases:
        if category is not None and case.category != category:
            continue
        sides = (
            _observe(case.baseline, evaluator_id),
            _observe(case.candidate, evaluator_id),
        )
        if sides in cells:
            counts[cells[sides]] += 1
        else:
            excluded.append(
                Exclusion(
                    case_id=case.case_id,
                    category=case.category,
                    baseline=sides[0],
                    candidate=sides[1],
                )
            )
    return PairedOutcomes(table=PairedBinaryTable(**counts), excluded=tuple(excluded))


def _observe(result: CaseResult | None, evaluator_id: str | None) -> Observation:
    if result is None:
        return Observation.MISSING
    if evaluator_id is None:
        return Observation(result.status.value)
    if not result.generation.ok:
        return Observation.ERRORED
    for score in result.scores:
        if score.evaluator.evaluator_id == evaluator_id:
            if score.error is not None:
                return Observation.ERRORED
            return Observation.PASSED if score.passed else Observation.FAILED
    return Observation.UNSCORED


def paired_measurements(matching: CaseMatching, metric: Metric) -> PairedMeasurements:
    """Keep the cases where both runs have a real measurement; record why others do not."""
    ids: list[str] = []
    old: list[float] = []
    new: list[float] = []
    excluded: list[MeasurementExclusion] = []
    for case in matching.cases:
        values = []
        sides: tuple[tuple[Literal["baseline", "candidate"], CaseResult | None], ...] = (
            ("baseline", case.baseline),
            ("candidate", case.candidate),
        )
        for side, result in sides:
            value = _measure(result, metric)
            if isinstance(value, str):
                excluded.append(MeasurementExclusion(case_id=case.case_id, side=side, reason=value))
            else:
                values.append(value)
        if len(values) == 2:
            ids.append(case.case_id)
            old.append(values[0])
            new.append(values[1])
    return PairedMeasurements(
        metric=metric,
        case_ids=tuple(ids),
        baseline=tuple(old),
        candidate=tuple(new),
        excluded=tuple(excluded),
    )


def _measure(
    result: CaseResult | None, metric: Metric
) -> float | Literal["missing", "errored", "cached", "unknown"]:
    if result is None:
        return "missing"
    generation = result.generation
    if not generation.ok:
        return "errored"
    if metric is Metric.TOTAL_TOKENS:
        return float(generation.usage.total_tokens) if generation.usage else "unknown"
    # A cache hit records zero latency and cost, which measures the cache and not the model.
    if generation.cached:
        return "cached"
    if metric is Metric.LATENCY_MS:
        return generation.latency_ms
    cost = generation.estimated_cost_usd
    return "unknown" if cost is None else cost
