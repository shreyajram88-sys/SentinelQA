"""Inputs and results of paired statistical analysis.

Every difference is candidate minus baseline. `None` means "not available", never zero.
"""

from enum import StrEnum
from typing import Literal

from pydantic import Field

from sentinelqa.domain.base import FrozenModel
from sentinelqa.domain.runs import CaseResult


class Observation(StrEnum):
    """What one run has for one case."""

    PASSED = "passed"
    FAILED = "failed"
    ERRORED = "errored"
    UNSCORED = "unscored"  # the case ran, but has no score from the requested evaluator
    MISSING = "missing"  # the run has no result for the case


class CasePair(FrozenModel):
    """One case id and what each run recorded for it."""

    case_id: str
    category: str
    baseline: CaseResult | None
    candidate: CaseResult | None


class CaseMatching(FrozenModel):
    """Every case known to either run, or expected by the caller, sorted by id."""

    cases: tuple[CasePair, ...]

    @property
    def complete(self) -> bool:
        return all(c.baseline is not None and c.candidate is not None for c in self.cases)


class PairedBinaryTable(FrozenModel):
    """The 2x2 table of cases that both runs passed or failed."""

    both_pass: int = Field(default=0, ge=0, strict=True)
    baseline_only_pass: int = Field(default=0, ge=0, strict=True)  # newly failing
    candidate_only_pass: int = Field(default=0, ge=0, strict=True)  # newly passing
    both_fail: int = Field(default=0, ge=0, strict=True)

    @property
    def pairs(self) -> int:
        return self.both_pass + self.baseline_only_pass + self.candidate_only_pass + self.both_fail


class Exclusion(FrozenModel):
    """A case left out of a binary table, with what each side had."""

    case_id: str
    category: str
    baseline: Observation
    candidate: Observation


class PairedOutcomes(FrozenModel):
    """`table.pairs + len(excluded)` is always the number of cases considered."""

    table: PairedBinaryTable
    excluded: tuple[Exclusion, ...] = ()

    @property
    def complete(self) -> bool:
        return not self.excluded


class Interval(FrozenModel):
    low: float
    high: float


class BinaryComparison(FrozenModel):
    """Paired pass/fail comparison. Rates cover only the cases in `outcomes.table`."""

    outcomes: PairedOutcomes
    confidence: float
    baseline_rate: float | None
    candidate_rate: float | None
    difference: float | None
    interval: Interval | None  # Newcombe interval for the difference
    p_value: float | None  # exact McNemar, two-sided


class Metric(StrEnum):
    """Per-case measurements. Lower is better for all of them."""

    LATENCY_MS = "latency_ms"
    TOTAL_TOKENS = "total_tokens"
    COST_USD = "cost_usd"


class MeasurementExclusion(FrozenModel):
    case_id: str
    side: Literal["baseline", "candidate"]
    reason: Literal["missing", "errored", "cached", "unknown"]


class PairedMeasurements(FrozenModel):
    """Aligned values: position `i` of each tuple belongs to `case_ids[i]`."""

    metric: Metric
    case_ids: tuple[str, ...] = ()
    baseline: tuple[float, ...] = ()
    candidate: tuple[float, ...] = ()
    excluded: tuple[MeasurementExclusion, ...] = ()


class BootstrapComparison(FrozenModel):
    """Paired bootstrap of means. A negative difference means the candidate is lower."""

    status: Literal["ok", "no_data", "insufficient_data"]
    pairs: int
    confidence: float
    seed: int
    resamples: int
    baseline_mean: float | None = None
    candidate_mean: float | None = None
    mean_difference: float | None = None
    relative_difference: float | None = None  # candidate_mean / baseline_mean - 1
    difference_interval: Interval | None = None
    relative_interval: Interval | None = None
