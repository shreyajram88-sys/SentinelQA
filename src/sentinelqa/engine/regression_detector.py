"""Turn two runs into a verdict.

A regression needs both practical size (a drop beyond the policy's tolerance) and statistical
evidence (an exact McNemar test on paired cases). Missing, errored or unpaired cases can block
a verdict but can never improve one.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from sentinelqa.core.exceptions import ConflictError
from sentinelqa.domain.datasets import DatasetVersion
from sentinelqa.domain.evaluation import (
    Analysis,
    Baseline,
    CategoryResult,
    Classification,
    Comparison,
    MetricDelta,
    MetricTest,
    RegressionPolicy,
    RunMetrics,
)
from sentinelqa.domain.runs import CaseResult, RunRecord, Verdict
from sentinelqa.domain.statistics import (
    BinaryComparison,
    CaseMatching,
    Observation,
    PairedOutcomes,
)
from sentinelqa.engine.comparison import incompatibilities
from sentinelqa.engine.drift_detector import summarize_drift
from sentinelqa.engine.pairing import match_cases, paired_outcomes
from sentinelqa.engine.statistics import compare_binary, holm_adjust

SIGNIFICANCE_LEVEL = 0.05
PASS_RATE = "pass_rate"
_EPSILON = 1e-9
_DECIDED = (Observation.PASSED, Observation.FAILED)
_LISTED = 10  # case ids quoted in one reason


@dataclass(frozen=True)
class _Metric:
    name: str
    allowed: float
    result: BinaryComparison
    adjusted_p: float

    @property
    def difference(self) -> float:
        assert self.result.difference is not None  # callers require at least one pair
        return self.result.difference

    @property
    def significant(self) -> bool:
        return self.adjusted_p <= SIGNIFICANCE_LEVEL

    @property
    def beyond_tolerance(self) -> bool:
        return -self.difference > self.allowed + _EPSILON

    @property
    def regressed(self) -> bool:
        return self.beyond_tolerance and self.significant

    @property
    def worst_case(self) -> float:
        return _worst_case_difference(self.result.outcomes)

    @property
    def change(self) -> str:
        old, new = self.result.baseline_rate, self.result.candidate_rate
        verb = "fell" if self.difference < 0 else "rose"
        return f"{self.name} {verb} from {old:.1%} to {new:.1%}"


def compare(
    baseline_ref: Baseline,
    baseline: RunRecord,
    candidate: RunRecord,
    baseline_results: list[CaseResult],
    candidate_results: list[CaseResult],
    policy: RegressionPolicy,
    *,
    baseline_dataset: DatasetVersion | None = None,
    candidate_dataset: DatasetVersion | None = None,
) -> Comparison:
    matching: CaseMatching | None = None
    drift = (
        summarize_drift(baseline_dataset, candidate_dataset)
        if baseline_dataset and candidate_dataset
        else None
    )

    def outcome(
        verdict: Verdict,
        classification: Classification,
        reasons: list[str],
        causes: list[str] | None = None,
        metrics: Sequence[_Metric] = (),
        categories: Sequence[CategoryResult] = (),
    ) -> Comparison:
        overall = paired_outcomes(matching) if matching else None
        excluded = overall.excluded if overall else ()
        passed, failed = Observation.PASSED, Observation.FAILED
        changes = _changes(matching) if matching else []
        return Comparison(
            baseline_name=baseline_ref.name,
            baseline_run_id=baseline.run_id,
            candidate_run_id=candidate.run_id,
            verdict=verdict,
            reasons=tuple(reasons),
            inconclusive_causes=tuple(dict.fromkeys(causes or [])),
            deltas=tuple(_delta(m) for m in metrics),
            newly_failing=tuple(i for i, old, new in changes if (old, new) == (passed, failed)),
            newly_passing=tuple(i for i, old, new in changes if (old, new) == (failed, passed)),
            policy=policy,
            analysis=Analysis(
                classification=classification,
                significance_level=SIGNIFICANCE_LEVEL,
                paired_cases=overall.table.pairs if overall else 0,
                excluded=excluded,
                metrics=tuple(_evidence(m) for m in metrics),
                categories=tuple(categories),
                drift=drift,
            ),
        )

    def stop(classification: Classification, reasons: list[str], causes: list[str]) -> Comparison:
        return outcome(Verdict.INCONCLUSIVE, classification, reasons, causes)

    invalid, insufficient = Classification.INVALID_COMPARISON, Classification.INSUFFICIENT_DATA

    blockers = incompatibilities(baseline, candidate, policy)
    if blockers:
        reasons = [text for _, text in blockers]
        if drift:
            reasons.append(
                f"dataset drift: {len(drift.added)} case(s) added, "
                f"{len(drift.removed)} removed, {len(drift.changed)} changed"
            )
        return stop(invalid, reasons, [cause for cause, _ in blockers])
    if baseline.metrics is None or candidate.metrics is None:
        return stop(invalid, ["a run has no metrics"], ["missing_metric"])
    old_metrics = RunMetrics.model_validate(baseline.metrics)
    new_metrics = RunMetrics.model_validate(candidate.metrics)

    expected = (
        {case.case_id: case.category for case in baseline_dataset.cases}
        if baseline_dataset
        else None
    )
    try:
        matching = match_cases(baseline_results, candidate_results, expected=expected)
    except ConflictError as exc:
        return stop(invalid, [str(exc)], ["invalid_results"])

    totals = {len(matching.cases), old_metrics.total, new_metrics.total}
    if not matching.complete or len(totals) > 1:
        reason = "a run is missing results for some cases"
        return stop(insufficient, [reason], ["missing_cases"])
    for label, metrics in (("baseline", old_metrics), ("candidate", new_metrics)):
        if metrics.error_rate > policy.max_error_rate + _EPSILON:
            reason = f"{label} had {metrics.errored} of {metrics.total} cases fail to execute"
            return stop(insufficient, [reason], ["execution_errors"])
    overall = paired_outcomes(matching)
    if overall.table.pairs < policy.min_cases:
        reason = (
            f"only {overall.table.pairs} cases were evaluated in both runs; "
            f"the policy requires {policy.min_cases}"
        )
        return stop(insufficient, [reason], ["insufficient_data"])

    names = sorted(old_metrics.evaluator_pass_rates | new_metrics.evaluator_pass_rates)
    slices = {name: compare_binary(paired_outcomes(matching, evaluator_id=name)) for name in names}
    for name in names:
        rates = (
            old_metrics.evaluator_pass_rates.get(name),
            new_metrics.evaluator_pass_rates.get(name),
        )
        if None in rates or slices[name].p_value is None:
            return stop(invalid, [f"metric '{name}' is missing from one run"], ["missing_metric"])

    # The overall pass rate is the primary test and stays on its own. Evaluator and category
    # tests are one Holm family. A single category only repeats the pass rate, so it is not one.
    primary = compare_binary(overall)
    assert primary.p_value is not None
    by_category = {
        name: compare_binary(paired_outcomes(matching, category=name))
        for name in sorted({case.category for case in matching.cases})
    }
    gated = list(by_category) if len(by_category) > 1 else []
    tested = [name for name in gated if by_category[name].p_value is not None]
    adjusted = holm_adjust(
        [slices[name].p_value or 0.0 for name in names]
        + [by_category[name].p_value or 0.0 for name in tested]
    )
    measured = [_Metric(PASS_RATE, policy.max_pass_rate_drop, primary, primary.p_value)]
    measured += [
        _Metric(n, policy.metric_max_drop.get(n, policy.max_metric_drop), slices[n], p)
        for n, p in zip(names, adjusted[: len(names)], strict=True)
    ]
    category_p = dict(zip(tested, adjusted[len(names) :], strict=True))
    categories = [
        _category(name, result, category_p.get(name)) for name, result in by_category.items()
    ]

    regressions = [
        f"{m.change} (allowed drop {m.allowed:.1%}, p = {m.adjusted_p:.3g})"
        for m in measured
        if m.regressed
    ]
    doubts: list[tuple[str, str]] = []
    warnings: list[str] = []
    for m in measured:
        if m.beyond_tolerance and not m.significant:
            text = (
                f"{m.change} (allowed drop {m.allowed:.1%}), but the drop is not statistically "
                f"significant (p = {m.adjusted_p:.3g}); more cases are needed"
            )
            doubts.append(("not_significant", text))
        for text in _exclusion_doubts(m.name, m.result.outcomes, m.allowed, m.beyond_tolerance):
            doubts.append(("excluded_cases", text))

    allowed = policy.max_pass_rate_drop
    for c in categories if gated else []:
        label = f"category '{c.category}'"
        beyond = c.difference is not None and -c.difference > allowed + _EPSILON
        outcomes = by_category[c.category].outcomes
        for text in _exclusion_doubts(label, outcomes, allowed, beyond):
            doubts.append(("excluded_cases", text))
        if not beyond:
            continue
        text = f"{label} fell from {c.baseline_rate:.1%} to {c.candidate_rate:.1%}"
        if c.adjusted_p_value is not None and c.adjusted_p_value <= SIGNIFICANCE_LEVEL:
            regressions.append(f"{text} (p = {c.adjusted_p_value:.3g})")
        else:
            warnings.append(f"{text} on {c.pairs} case(s); too little evidence to confirm")

    risen = [m for m in measured if m.difference >= policy.min_improvement - _EPSILON]
    improved = [m for m in risen if m.significant]
    complete = all(m.result.outcomes.complete for m in measured)
    table = overall.table
    lost, gained = table.baseline_only_pass, table.candidate_only_pass
    if lost and gained:
        warnings.append(
            f"offsetting changes: {lost} case(s) newly fail and {gained} newly pass "
            f"({(lost + gained) / table.pairs:.1%} of {table.pairs} paired cases changed "
            "outcome); the net pass rate does not show that behaviour is unchanged"
        )

    if overall.excluded:
        ids = ", ".join(e.case_id for e in overall.excluded[:_LISTED])
        more = "" if len(overall.excluded) <= _LISTED else ", ..."
        warnings.append(
            f"{len(overall.excluded)} case(s) excluded because they were not evaluated in "
            f"both runs: {ids}{more}"
        )
    warnings += [
        f"{m.change}, but the rise is not statistically significant (p = {m.adjusted_p:.3g})"
        for m in risen
        if not m.significant
    ]
    if improved and not complete:
        warnings.append("no improvement is claimed while cases are excluded")

    notes = [f"warning: {text}" for text in warnings]
    doubt_texts = [text for _, text in doubts]
    if regressions:
        verdict, classification = Verdict.REGRESSION, Classification.REGRESSION
        reasons = regressions + doubt_texts + notes
        return outcome(verdict, classification, reasons, None, measured, categories)
    if doubts:
        causes = [cause for cause, _ in doubts]
        classification = Classification.INCONCLUSIVE
        reasons = doubt_texts + notes
        return outcome(Verdict.INCONCLUSIVE, classification, reasons, causes, measured, categories)
    if improved and complete:
        verdict = Verdict.IMPROVEMENT
        classification = Classification.SIGNIFICANT_IMPROVEMENT
        reasons = [f"{m.change} (p = {m.adjusted_p:.3g})" for m in improved] + notes
    else:
        verdict, classification = Verdict.PASS, Classification.NO_MEANINGFUL_CHANGE
        reasons = ["no confirmed change beyond the policy thresholds"] + notes
        interval = primary.interval
        if interval and -interval.low > policy.max_pass_rate_drop + _EPSILON:
            seen = "no case changed outcome, but " if not lost and not gained else ""
            reasons.append(
                f"warning: insufficient evidence: {seen}with {table.pairs} paired cases a drop "
                f"of up to {-interval.low:.1%} cannot be ruled out; this does not show that "
                "the candidate is equivalent"
            )
    return outcome(verdict, classification, reasons, None, measured, categories)


def _changes(matching: CaseMatching) -> list[tuple[str, Observation, Observation]]:
    found = []
    for case in matching.cases:
        if case.baseline and case.candidate:
            old = Observation(case.baseline.status.value)
            new = Observation(case.candidate.status.value)
            found.append((case.case_id, old, new))
    return found


def _category(name: str, result: BinaryComparison, adjusted_p: float | None) -> CategoryResult:
    return CategoryResult(
        category=name,
        pairs=result.outcomes.table.pairs,
        excluded=len(result.outcomes.excluded),
        baseline_rate=result.baseline_rate,
        candidate_rate=result.candidate_rate,
        difference=result.difference,
        p_value=result.p_value,
        adjusted_p_value=adjusted_p,
    )


def _exclusion_doubts(
    label: str, outcomes: PairedOutcomes, allowed: float, beyond_tolerance: bool
) -> list[str]:
    """Why excluded cases stop this slice from passing. Shares are of all cases in the slice."""
    excluded = outcomes.excluded
    if not excluded:
        return []
    total = outcomes.table.pairs + len(excluded)
    if outcomes.table.pairs == 0:
        return [f"{label}: could not be compared, all {total} case(s) were excluded"]
    # Never netted against gains: these passed before and have no candidate result now.
    unevaluated = sum(
        e.baseline is Observation.PASSED and e.candidate not in _DECIDED for e in excluded
    )
    if unevaluated / total > allowed + _EPSILON:
        return [
            f"{label}: {unevaluated} of {total} case(s) passed before and were not evaluated by "
            f"the candidate ({unevaluated / total:.1%}, allowed {allowed:.1%})"
        ]
    worst = _worst_case_difference(outcomes)
    if not beyond_tolerance and -worst > allowed + _EPSILON:
        return [
            f"{label}: excluded cases could hide a drop of up to {-worst:.1%} "
            f"(allowed {allowed:.1%})"
        ]
    return []


def _worst_case_difference(outcomes: PairedOutcomes) -> float:
    """Fill every unknown side against the candidate: baseline passed, candidate failed."""
    table = outcomes.table
    gained, lost = table.candidate_only_pass, table.baseline_only_pass
    for case in outcomes.excluded:
        old = case.baseline if case.baseline in _DECIDED else Observation.PASSED
        new = case.candidate if case.candidate in _DECIDED else Observation.FAILED
        gained += old is Observation.FAILED and new is Observation.PASSED
        lost += old is Observation.PASSED and new is Observation.FAILED
    return (gained - lost) / (table.pairs + len(outcomes.excluded))


def _delta(metric: _Metric) -> MetricDelta:
    old, new = metric.result.baseline_rate, metric.result.candidate_rate
    assert old is not None and new is not None
    return MetricDelta(
        metric=metric.name,
        baseline=old,
        candidate=new,
        delta=metric.difference,
        allowed_drop=metric.allowed,
        regressed=metric.regressed,
    )


def _evidence(metric: _Metric) -> MetricTest:
    result = metric.result
    assert result.interval is not None and result.p_value is not None
    return MetricTest(
        metric=metric.name,
        pairs=result.outcomes.table.pairs,
        difference=metric.difference,
        interval=result.interval,
        p_value=result.p_value,
        adjusted_p_value=metric.adjusted_p,
        worst_case_difference=metric.worst_case,
    )
