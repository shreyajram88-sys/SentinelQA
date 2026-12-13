"""The configured level reaches every quality test and interval."""

import pytest
from test_regression_detector import fails, judge, passes

from sentinelqa.domain.runs import Verdict
from sentinelqa.engine.statistics import newcombe_interval


@pytest.mark.parametrize(("level", "needed"), [(0.1, 5), (0.05, 6), (0.01, 8), (0.001, 11)])
def test_failures_needed_to_confirm_a_regression(level: float, needed: int) -> None:
    short = judge(passes(40), fails(needed - 1) + passes(41 - needed), significance_level=level)
    enough = judge(passes(40), fails(needed) + passes(40 - needed), significance_level=level)
    assert short.verdict is Verdict.INCONCLUSIVE
    assert enough.verdict is Verdict.REGRESSION
    assert enough.analysis and enough.analysis.significance_level == level


def test_intervals_use_one_minus_the_level() -> None:
    found = judge(passes(40), fails(8) + passes(32), significance_level=0.01)
    assert found.analysis
    interval = found.analysis.metrics[0].interval
    from sentinelqa.domain.statistics import PairedBinaryTable

    table = PairedBinaryTable(both_pass=32, baseline_only_pass=8)
    assert interval == newcombe_interval(table, 0.99)
    assert interval != newcombe_interval(table, 0.95)
