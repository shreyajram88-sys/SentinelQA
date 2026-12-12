"""Stored runs can be analysed with the statistical functions without changing verdicts."""

from collections.abc import Iterator

import pytest

from sentinelqa.bootstrap import Services
from sentinelqa.core.config import Settings
from sentinelqa.domain.datasets import DatasetVersion, TestCase
from sentinelqa.domain.evaluation import EvaluationSuite, EvaluatorSpec
from sentinelqa.domain.generation import GenerationRequest
from sentinelqa.domain.prompts import PromptVersion
from sentinelqa.domain.statistics import Metric
from sentinelqa.engine.pairing import match_cases, paired_measurements, paired_outcomes
from sentinelqa.engine.statistics import bootstrap_paired, compare_binary, holm_adjust
from sentinelqa.providers.mock_provider import MockProvider
from sentinelqa.providers.resilient import ResilientProvider
from sentinelqa.workflows import open_services

DATASET = DatasetVersion(
    name="d",
    cases=tuple(
        TestCase(case_id=f"c{i:02}", inputs={"n": i}, expected="ok", category=f"g{i % 2}")
        for i in range(20)
    ),
)
PROMPT = PromptVersion(name="p", template="{{n}}")
SUITE = EvaluationSuite(name="s", evaluators=(EvaluatorSpec(id="exact", type="exact_match"),))


@pytest.fixture
def services(settings: Settings) -> Iterator[Services]:
    built = open_services(settings)
    yield built
    built.close()


def provider(wrong: int) -> ResilientProvider:
    def respond(request: GenerationRequest) -> str:
        return "bad" if int(request.messages[-1].content) < wrong else "ok"

    return ResilientProvider(MockProvider(responder=respond), max_retries=0)


def test_stored_results_feed_the_statistics(services: Services) -> None:
    old = services.evaluation.run(DATASET, PROMPT, SUITE, provider(0))
    new = services.evaluation.run(DATASET, PROMPT, SUITE, provider(8))
    matching = match_cases(
        services.runs.results(old.run_id),
        services.runs.results(new.run_id),
        expected={c.case_id: c.category for c in DATASET.cases},
    )
    overall = compare_binary(paired_outcomes(matching))
    assert overall.outcomes.complete and overall.outcomes.table.baseline_only_pass == 8
    assert overall.difference == pytest.approx(-0.4)
    assert overall.p_value == pytest.approx(2 / 2**8)
    assert overall.interval and overall.interval.high < 0

    by_category = [compare_binary(paired_outcomes(matching, category=c)) for c in ("g0", "g1")]
    raw = [r.p_value for r in by_category if r.p_value is not None]
    assert holm_adjust(raw) == pytest.approx((2 * 2 / 2**4,) * 2)

    tokens = paired_measurements(matching, Metric.TOTAL_TOKENS)
    assert len(tokens.case_ids) == 20
    assert bootstrap_paired(tokens.baseline, tokens.candidate).status == "ok"
    assert overall.model_validate_json(overall.model_dump_json()) == overall

    # the verdict uses the same evidence
    services.evaluation.set_baseline("m", old.run_id)
    comparison = services.evaluation.compare(new.run_id, "m")
    assert (comparison.verdict.value, comparison.method) == ("regression", "paired_threshold")
