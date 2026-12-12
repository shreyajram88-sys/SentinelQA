"""Decide whether two runs may be compared at all."""

from sentinelqa.domain.evaluation import RegressionPolicy
from sentinelqa.domain.runs import RunRecord, RunStatus


def incompatibilities(
    baseline: RunRecord, candidate: RunRecord, policy: RegressionPolicy
) -> list[tuple[str, str]]:
    """Return (cause, explanation) pairs. The prompt is expected to differ and is not checked."""
    old, new = baseline.config, candidate.config
    found: list[tuple[str, str]] = []
    if RunStatus.COMPLETED is not baseline.status or RunStatus.COMPLETED is not candidate.status:
        found.append(("incomplete_run", "both runs must have completed"))
    if (old.dataset_name, old.dataset_hash) != (new.dataset_name, new.dataset_hash):
        found.append(("dataset_changed", "the runs used different dataset content"))
    if set(old.evaluators) != set(new.evaluators):
        found.append(("evaluator_changed", "evaluator set, version or configuration differs"))
    if old.provider != new.provider:
        found.append(("config_changed", "the runs used different providers"))
    if old.model != new.model and not policy.allow_model_change:
        found.append(("config_changed", "the runs used different models"))
    changed = (old.parameters, old.seed) != (new.parameters, new.seed)
    if changed and not policy.allow_parameter_change:
        found.append(("config_changed", "generation parameters or seed differ"))
    return found
