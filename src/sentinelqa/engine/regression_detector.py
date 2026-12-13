"""Turn two runs into a verdict.

A regression needs both practical size (a drop beyond the policy's tolerance) and statistical
evidence (an exact McNemar test on paired cases). Missing, errored or unpaired cases can block
a verdict but can never improve one.

Two thresholds are used. Only corrected evidence declares a regression or an improvement, while
unadjusted evidence of a decline is enough to withhold PASS and IMPROVEMENT, so that what is
measured elsewhere cannot turn a doubtful decline into a pass.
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
    MeasurementResult,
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
from sentinelqa.engine.measurement_gates import evaluate_gates
from sentinelqa.engine.pairing import match_cases, paired_outcomes
from sentinelqa.engine.statistics import compare_binary, holm_adjust

PASS_RATE = "pass_rate"
REFERENCE_LEVEL = 0.05  # a stricter configured level never turns evidence at this one into a pass
UNCONFIRMED_CATEGORY_DROP = 0.10
UNEVALUATED_PASSING_LIMIT = 0.05
_EPSILON = 1e-9
_DECIDED = (Observation.PASSED, Observation.FAILED)
_LISTED = 10  # case ids quoted in one reason


@dataclass(frozen=True)
class _Metric:
    name: str
    allowed: float
    result: BinaryComparison
    adjusted_p: float
    alpha: float

    @property
    def difference(self) -> float:
        assert self.result.difference is not None  # callers require at least one pair
        return self.result.difference

    @property
    def significant(self) -> bool:
        return self.adjusted_p <= self.alpha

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


def category_thresholds(policy: RegressionPolicy) -> tuple[float, float]:
    """(drop that counts once confirmed, drop that blocks even without confirmation)."""
    if policy.category_max_drop is not None:
        return policy.category_max_drop, policy.category_max_drop
    confirmed = policy.max_pass_rate_drop
    return confirmed, max(confirmed, UNCONFIRMED_CATEGORY_DROP)


def unevaluated_limit(policy: RegressionPolicy, tolerance: float) -> float:
    """Largest share of previously passing cases the candidate may leave unevaluated."""
    if policy.max_unevaluated_passing_rate is not None:
        return policy.max_unevaluated_passing_rate
    return min(tolerance, UNEVALUATED_PASSING_LIMIT)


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
    alpha = policy.significance_level
    confidence = 1 - alpha  # intervals and tests always use the same level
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
        measurements: Sequence[MeasurementResult] = (),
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
                significance_level=alpha,
                paired_cases=overall.table.pairs if overall else 0,
                excluded=excluded,
                metrics=tuple(_evidence(m) for m in metrics),
                categories=tuple(categories),
                drift=drift,
                measurements=tuple(measurements),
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
    slices = {
        name: compare_binary(paired_outcomes(matching, evaluator_id=name), confidence)
        for name in names
    }
    for name in names:
        rates = (
            old_metrics.evaluator_pass_rates.get(name),
            new_metrics.evaluator_pass_rates.get(name),
        )
        if None in rates or slices[name].p_value is None:
            return stop(invalid, [f"metric '{name}' is missing from one run"], ["missing_metric"])

    # The overall pass rate is the primary test and stays on its own, at alpha. Evaluator and
    # category tests are one Holm family at alpha / 2, so that falsely declaring either kind of
    # drop stays within alpha together. A single category only repeats the pass rate, so it is
    # not one.
    primary = compare_binary(overall, confidence)
    assert primary.p_value is not None
    by_category = {
        name: compare_binary(paired_outcomes(matching, category=name), confidence)
        for name in sorted({case.category for case in matching.cases})
    }
    gated = list(by_category) if len(by_category) > 1 else []
    tested = [name for name in gated if by_category[name].p_value is not None]
    holm = holm_adjust(
        [slices[name].p_value or 0.0 for name in names]
        + [by_category[name].p_value or 0.0 for name in tested]
    )
    # Doubled, so that `adjusted <= alpha` is exactly Holm at alpha / 2.
    adjusted = tuple(min(1.0, 2 * p) for p in holm)
    measured = [_Metric(PASS_RATE, policy.max_pass_rate_drop, primary, primary.p_value, alpha)]
    measured += [
        _Metric(n, policy.metric_max_drop.get(n, policy.max_metric_drop), slices[n], p, alpha)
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
        limit = unevaluated_limit(policy, m.allowed)
        for text in _exclusion_doubts(
            m.name, m.result.outcomes, m.allowed, m.beyond_tolerance, limit
        ):
            doubts.append(("excluded_cases", text))
        if m.allowed >= 1:
            warnings.append(f"the tolerance for {m.name} is 100%, so its quality cannot fail")

    reference = max(alpha, REFERENCE_LEVEL)
    confirmed, unconfirmed = category_thresholds(policy)
    for c in categories if gated else []:
        label = f"category '{c.category}'"
        drop = None if c.difference is None else -c.difference
        beyond = drop is not None and drop > confirmed + _EPSILON
        outcomes = by_category[c.category].outcomes
        limit = unevaluated_limit(policy, confirmed)
        # A drop beyond tolerance that only warns must not skip the worst-case check.
        blocked = (
            drop is not None
            and c.p_value is not None
            and ((beyond and c.p_value <= reference) or drop > unconfirmed + _EPSILON)
        )
        for text in _exclusion_doubts(label, outcomes, confirmed, blocked, limit):
            doubts.append(("excluded_cases", text))
        if drop is None or drop <= _EPSILON:
            continue
        raw, p = c.p_value, c.adjusted_p_value
        assert raw is not None and p is not None
        evidence = f"unadjusted p = {raw:.3g}, adjusted p = {p:.3g}"
        text = (
            f"{label} fell from {c.baseline_rate:.1%} to {c.candidate_rate:.1%} "
            f"on {c.pairs} case(s)"
        )
        if beyond and p <= alpha:
            regressions.append(f"{text} ({evidence})")
        elif beyond and raw <= reference:
            doubt = (
                f"{text}; unadjusted p = {raw:.3g} is at or below {reference:g}, but the drop "
                f"is not confirmed: adjusted p = {p:.3g}, not at the configured level {alpha:g}"
            )
            doubts.append(("not_significant", doubt))
        elif drop > unconfirmed + _EPSILON:
            doubt = (
                f"{text} (unconfirmed limit {unconfirmed:.1%}), but the drop is not "
                f"statistically significant ({evidence}); more cases are needed"
            )
            doubts.append(("not_significant", doubt))
        else:
            why = "too little evidence to confirm" if beyond else "within the tolerance"
            warnings.append(f"{text}; {why}")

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

    if policy.max_newly_failing_rate is not None:
        # Never netted against newly passing cases; unevaluated passing cases count too.
        total = table.pairs + len(overall.excluded)
        newly = lost + _unevaluated_passing(overall)
        if newly / total > policy.max_newly_failing_rate + _EPSILON:
            text = (
                f"{newly} of {total} case(s) newly fail or were not evaluated "
                f"({newly / total:.1%}, allowed {policy.max_newly_failing_rate:.1%})"
            )
            doubts.append(("offsetting_changes", text))

    gates = evaluate_gates(matching, policy)
    for gate in gates:
        if gate.outcome == "regression":
            regressions.append(gate.detail)
        elif gate.outcome == "inconclusive":
            doubts.append(("measurement", gate.detail))
        elif "not ruled out" in gate.detail:
            warnings.append(gate.detail)

    # An improvement is not claimed while anything measured has fallen on unadjusted evidence.
    fallen = [
        m.name
        for m in measured
        if m.difference < 0 and m.result.p_value is not None and m.result.p_value <= reference
    ]
    fallen += [
        f"category '{c.category}'"
        for c in (categories if gated else [])
        if c.difference is not None
        and c.difference < 0
        and c.p_value is not None
        and c.p_value <= reference
    ]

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
    if improved and fallen:
        warnings.append(
            f"no improvement is claimed: {', '.join(fallen)} fell significantly "
            f"(unadjusted p <= {reference:g})"
        )

    notes = [f"warning: {text}" for text in warnings]
    doubt_texts = [text for _, text in doubts]
    if regressions:
        verdict, classification = Verdict.REGRESSION, Classification.REGRESSION
        reasons = regressions + doubt_texts + notes
        return outcome(verdict, classification, reasons, None, measured, categories, gates)
    if doubts:
        causes = [cause for cause, _ in doubts]
        classification = Classification.INCONCLUSIVE
        reasons = doubt_texts + notes
        return outcome(
            Verdict.INCONCLUSIVE, classification, reasons, causes, measured, categories, gates
        )
    if improved and complete and not fallen:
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
    return outcome(verdict, classification, reasons, None, measured, categories, gates)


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


def _unevaluated_passing(outcomes: PairedOutcomes) -> int:
    """Cases that passed before and have no candidate result now."""
    return sum(
        e.baseline is Observation.PASSED and e.candidate not in _DECIDED for e in outcomes.excluded
    )


def _exclusion_doubts(
    label: str, outcomes: PairedOutcomes, allowed: float, already_blocked: bool, limit: float
) -> list[str]:
    """Why excluded cases stop this slice from passing. Shares are of all cases in the slice.

    `already_blocked` means the observed drop alone stops a PASS, so the worst case adds nothing.
    """
    excluded = outcomes.excluded
    if not excluded:
        return []
    total = outcomes.table.pairs + len(excluded)
    if outcomes.table.pairs == 0:
        return [f"{label}: could not be compared, all {total} case(s) were excluded"]
    # Never netted against gains.
    unevaluated = _unevaluated_passing(outcomes)
    if unevaluated / total > limit + _EPSILON:
        return [
            f"{label}: {unevaluated} of {total} case(s) passed before and were not evaluated by "
            f"the candidate ({unevaluated / total:.1%}, allowed {limit:.1%})"
        ]
    worst = _worst_case_difference(outcomes)
    if not already_blocked and -worst > allowed + _EPSILON:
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
