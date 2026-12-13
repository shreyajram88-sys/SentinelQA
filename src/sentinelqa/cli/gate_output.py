"""Explain a comparison in plain text. ASCII only: Windows consoles may not print more."""

from sentinelqa.domain.evaluation import Comparison, MetricDelta
from sentinelqa.domain.runs import Verdict
from sentinelqa.domain.statistics import Observation
from sentinelqa.engine.regression_detector import (
    REFERENCE_LEVEL,
    category_thresholds,
    unevaluated_limit,
)
from sentinelqa.engine.statistics import mcnemar_exact

_CAUSES = {
    "not_significant": "not enough statistical evidence",
    "excluded_cases": "unevaluated cases",
    "offsetting_changes": "too many newly failing cases",
    "measurement": "measurement gate without a clear result",
    "missing_cases": "missing results",
    "execution_errors": "execution errors",
    "insufficient_data": "too few cases",
}
_INCOMPATIBLE = "runs that cannot be compared"
_WARNING = "warning: "


def render_comparison(comparison: Comparison, exit_code: int) -> list[str]:
    analysis = comparison.analysis
    lines = [f"  VERDICT: {comparison.verdict.value.upper()} (exit {exit_code})"]
    if analysis:
        lines.append(f"    classification: {analysis.classification.value}")
    if comparison.verdict is Verdict.INCONCLUSIVE:
        causes = dict.fromkeys(
            _CAUSES.get(c, _INCOMPATIBLE) for c in comparison.inconclusive_causes
        )
        lines.append(f"    blocked by: {', '.join(causes)}")
    elif comparison.verdict is Verdict.REGRESSION:
        lines.append("    blocked by: confirmed regression")
    lines += [f"    - {r}" for r in comparison.reasons if not r.startswith(_WARNING)]

    lines += _metrics(comparison)
    lines += _categories(comparison)
    lines += _cases(comparison)
    if analysis and analysis.measurements:
        lines.append("    measurements (lower is better):")
        lines += [f"      [{m.outcome}] {m.detail}" for m in analysis.measurements]
    elif comparison.policy.max_relative_increase:
        lines.append("    measurements: not evaluated, the comparison stopped earlier")

    warnings = [r.removeprefix(_WARNING) for r in comparison.reasons if r.startswith(_WARNING)]
    if warnings:
        lines.append("    warnings:")
        lines += [f"      - {w}" for w in warnings]
    if comparison.newly_failing:
        lines.append(f"    newly failing: {', '.join(comparison.newly_failing)}")
    lines.append(f"    policy: {_policy(comparison)}")
    if "not_significant" in comparison.inconclusive_causes:
        level = comparison.policy.significance_level
        needed = next(k for k in range(1, 1000) if mcnemar_exact(k, 0) <= level)
        lines.append(
            f"    note: at significance {level:g}, at least {needed} one-way failures are needed "
            "to confirm a drop (more when several tests are corrected)"
        )
    return lines


def _metrics(comparison: Comparison) -> list[str]:
    if not comparison.deltas:
        return []
    tests = {m.metric: m for m in comparison.analysis.metrics} if comparison.analysis else {}
    lines = ["    pass rate and evaluators (paired cases):"]
    for delta in comparison.deltas:
        text = f"      {delta.metric}: {_change(delta)}, allowed drop {delta.allowed_drop:.1%}"
        test = tests.get(delta.metric)
        if test:
            text += (
                f", p {test.p_value:.3g}, adjusted p {test.adjusted_p_value:.3g}, interval "
                f"{test.interval.low:+.1%} to {test.interval.high:+.1%}, n={test.pairs}"
            )
        lines.append(text + (" REGRESSED" if delta.regressed else ""))
    return lines


def _change(delta: MetricDelta) -> str:
    return f"{delta.baseline:.1%} -> {delta.candidate:.1%}"


def _categories(comparison: Comparison) -> list[str]:
    analysis = comparison.analysis
    if not analysis or not analysis.categories:
        return []
    if len(analysis.categories) == 1:
        lines = ["    categories (only one: the overall pass-rate rule covers it):"]
    else:
        confirmed, unconfirmed = category_thresholds(comparison.policy)
        level = comparison.policy.significance_level
        lines = [
            f"    categories (regression beyond {confirmed:.1%} if adjusted p <= {level:g}; "
            f"inconclusive beyond {confirmed:.1%} if unadjusted p <= "
            f"{max(level, REFERENCE_LEVEL):g}, or beyond {unconfirmed:.1%} regardless):"
        ]
    for c in analysis.categories:
        rates = (
            "no paired cases"
            if c.baseline_rate is None or c.candidate_rate is None
            else f"{c.baseline_rate:.1%} -> {c.candidate_rate:.1%}"
        )
        text = f"      {c.category}: {rates}, n={c.pairs}, excluded {c.excluded}"
        if c.p_value is not None and c.adjusted_p_value is not None:
            text += f", p {c.p_value:.3g}, adjusted p {c.adjusted_p_value:.3g}"
        lines.append(text)
    return lines


def _cases(comparison: Comparison) -> list[str]:
    analysis = comparison.analysis
    if not analysis or not (analysis.paired_cases or analysis.excluded):
        return []
    excluded = analysis.excluded
    counts = []
    for side in ("baseline", "candidate"):
        states = [getattr(e, side) for e in excluded]
        counts.append(
            f"{side} errored {states.count(Observation.ERRORED)}, "
            f"missing {states.count(Observation.MISSING)}"
        )
    unevaluated = sum(
        e.baseline is Observation.PASSED
        and e.candidate not in (Observation.PASSED, Observation.FAILED)
        for e in excluded
    )
    return [
        f"    cases: paired {analysis.paired_cases}, excluded {len(excluded)} "
        f"({'; '.join(counts)})",
        f"    passed before and not evaluated now: {unevaluated}; newly failing "
        f"{len(comparison.newly_failing)}, newly passing {len(comparison.newly_passing)}",
    ]


def _policy(comparison: Comparison) -> str:
    policy = comparison.policy
    level = policy.significance_level
    parts = [
        f"significance {level:g}",
        f"pass-rate drop {policy.max_pass_rate_drop:.1%}",
        f"pass-rate unevaluated limit {unevaluated_limit(policy, policy.max_pass_rate_drop):.1%}",
        f"errors {policy.max_error_rate:.1%}",
        f"min cases {policy.min_cases}",
    ]
    if policy.max_newly_failing_rate is not None:
        parts.append(f"newly failing {policy.max_newly_failing_rate:.1%}")
    return ", ".join(parts)
