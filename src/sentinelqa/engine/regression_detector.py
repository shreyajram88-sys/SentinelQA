"""Threshold-based verdicts. No statistical significance is computed or implied."""

from sentinelqa.domain.evaluation import (
    Baseline,
    Comparison,
    MetricDelta,
    RegressionPolicy,
    RunMetrics,
)
from sentinelqa.domain.runs import CaseResult, CaseStatus, RunRecord, Verdict
from sentinelqa.engine.comparison import incompatibilities

_EPSILON = 1e-9
PASS_RATE = "pass_rate"


def compare(
    baseline_ref: Baseline,
    baseline: RunRecord,
    candidate: RunRecord,
    baseline_results: list[CaseResult],
    candidate_results: list[CaseResult],
    policy: RegressionPolicy,
) -> Comparison:
    def outcome(
        verdict: Verdict,
        reasons: list[str],
        causes: list[str] | None = None,
        deltas: list[MetricDelta] | None = None,
    ) -> Comparison:
        old = {r.case_id: r.status for r in baseline_results}
        new = {r.case_id: r.status for r in candidate_results}
        comparable = not causes
        passed, failed = CaseStatus.PASSED, CaseStatus.FAILED
        shared = sorted(old.keys() & new.keys()) if comparable else []
        return Comparison(
            baseline_name=baseline_ref.name,
            baseline_run_id=baseline.run_id,
            candidate_run_id=candidate.run_id,
            verdict=verdict,
            reasons=tuple(reasons),
            inconclusive_causes=tuple(dict.fromkeys(causes or [])),
            deltas=tuple(deltas or []),
            newly_failing=tuple(i for i in shared if old[i] is passed and new[i] is failed),
            newly_passing=tuple(i for i in shared if old[i] is failed and new[i] is passed),
            policy=policy,
        )

    blockers = incompatibilities(baseline, candidate, policy)
    if blockers:
        causes = [cause for cause, _ in blockers]
        return outcome(Verdict.INCONCLUSIVE, [text for _, text in blockers], causes)
    if baseline.metrics is None or candidate.metrics is None:
        return outcome(Verdict.INCONCLUSIVE, ["a run has no metrics"], ["missing_metric"])
    old_metrics = RunMetrics.model_validate(baseline.metrics)
    new_metrics = RunMetrics.model_validate(candidate.metrics)

    for label, metrics in (("baseline", old_metrics), ("candidate", new_metrics)):
        if metrics.error_rate > policy.max_error_rate + _EPSILON:
            reason = f"{label} had {metrics.errored} of {metrics.total} cases fail to execute"
            return outcome(Verdict.INCONCLUSIVE, [reason], ["execution_errors"])
    evaluated = min(m.passed + m.failed for m in (old_metrics, new_metrics))
    if evaluated < policy.min_cases:
        reason = f"only {evaluated} evaluated cases; the policy requires {policy.min_cases}"
        return outcome(Verdict.INCONCLUSIVE, [reason], ["insufficient_data"])

    pairs = [(PASS_RATE, old_metrics.pass_rate, new_metrics.pass_rate, policy.max_pass_rate_drop)]
    for name in sorted(old_metrics.evaluator_pass_rates | new_metrics.evaluator_pass_rates):
        pairs.append(
            (
                name,
                old_metrics.evaluator_pass_rates.get(name),
                new_metrics.evaluator_pass_rates.get(name),
                policy.metric_max_drop.get(name, policy.max_metric_drop),
            )
        )

    deltas: list[MetricDelta] = []
    for name, old_value, new_value, allowed in pairs:
        if old_value is None or new_value is None:
            reason = f"metric '{name}' is missing from one run"
            return outcome(Verdict.INCONCLUSIVE, [reason], ["missing_metric"])
        delta = new_value - old_value
        deltas.append(
            MetricDelta(
                metric=name,
                baseline=old_value,
                candidate=new_value,
                delta=delta,
                allowed_drop=allowed,
                regressed=-delta > allowed + _EPSILON,
            )
        )

    worse = [d for d in deltas if d.regressed]
    if worse:
        reasons = [
            f"{d.metric} fell from {d.baseline:.1%} to {d.candidate:.1%} "
            f"(allowed drop {d.allowed_drop:.1%})"
            for d in worse
        ]
        return outcome(Verdict.REGRESSION, reasons, deltas=deltas)
    better = [d for d in deltas if d.delta >= policy.min_improvement - _EPSILON]
    if better:
        reasons = [f"{d.metric} rose from {d.baseline:.1%} to {d.candidate:.1%}" for d in better]
        return outcome(Verdict.IMPROVEMENT, reasons, deltas=deltas)
    return outcome(Verdict.PASS, ["no metric moved beyond its threshold"], deltas=deltas)
