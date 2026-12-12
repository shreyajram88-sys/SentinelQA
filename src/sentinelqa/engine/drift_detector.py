"""Summarise how the cases of two dataset versions differ."""

from collections import Counter

from sentinelqa.domain.datasets import DatasetVersion
from sentinelqa.domain.evaluation import DriftSummary


def summarize_drift(baseline: DatasetVersion, candidate: DatasetVersion) -> DriftSummary | None:
    """Return None when both versions hold the same cases, in any order."""
    if baseline.content_hash == candidate.content_hash:
        return None
    old = {case.case_id: case for case in baseline.cases}
    new = {case.case_id: case for case in candidate.cases}
    return DriftSummary(
        added=tuple(sorted(new.keys() - old.keys())),
        removed=tuple(sorted(old.keys() - new.keys())),
        changed=tuple(sorted(i for i in old.keys() & new.keys() if old[i] != new[i])),
        baseline_categories=dict(sorted(Counter(c.category for c in baseline.cases).items())),
        candidate_categories=dict(sorted(Counter(c.category for c in candidate.cases).items())),
    )
