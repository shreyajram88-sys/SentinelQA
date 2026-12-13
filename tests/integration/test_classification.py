"""Verdict classification: practical size, statistical evidence and completeness."""

import json
from collections.abc import Iterable, Iterator
from pathlib import Path

import pytest

from sentinelqa.bootstrap import Services
from sentinelqa.cli.commands import main
from sentinelqa.core.config import Settings, get_settings
from sentinelqa.domain.datasets import DatasetVersion, TestCase
from sentinelqa.domain.evaluation import (
    Baseline,
    Classification,
    Comparison,
    EvaluationSuite,
    EvaluatorSpec,
    RegressionPolicy,
)
from sentinelqa.domain.generation import GenerationRequest, ProviderErrorInfo, ProviderErrorKind
from sentinelqa.domain.prompts import PromptVersion
from sentinelqa.domain.runs import Verdict
from sentinelqa.engine.drift_detector import summarize_drift
from sentinelqa.engine.regression_detector import compare
from sentinelqa.providers.base import ProviderError
from sentinelqa.providers.mock_provider import MockProvider
from sentinelqa.providers.resilient import ResilientProvider
from sentinelqa.workflows import open_services, write_reports

ROOT = Path(__file__).resolve().parents[2]
PROMPT = PromptVersion(name="p", template="{{n}}")


@pytest.fixture
def services(settings: Settings) -> Iterator[Services]:
    built = open_services(settings)
    yield built
    built.close()


def dataset(size: int = 20, first_category: int = 10) -> DatasetVersion:
    return DatasetVersion(
        name="d",
        cases=tuple(
            TestCase(
                case_id=f"c{i:03}",
                inputs={"n": i},
                expected="ok",
                category="a" if i < first_category else "b",
            )
            for i in range(size)
        ),
    )


def provider(wrong: Iterable[int] = (), down: Iterable[int] = ()) -> ResilientProvider:
    wrong, down = set(wrong), set(down)

    def respond(request: GenerationRequest) -> str:
        number = int(request.messages[-1].content)
        if number in down:
            raise ProviderError(ProviderErrorInfo(kind=ProviderErrorKind.SERVER, message="down"))
        return "bad" if number in wrong else "ok"

    return ResilientProvider(MockProvider(responder=respond), max_retries=0)


def judge(
    services: Services,
    before: ResilientProvider,
    after: ResilientProvider,
    policy: RegressionPolicy | None = None,
    data: DatasetVersion | None = None,
    new_data: DatasetVersion | None = None,
) -> Comparison:
    suite = EvaluationSuite(
        name="s",
        policy=policy or RegressionPolicy(),
        evaluators=(EvaluatorSpec(id="exact", type="exact_match"),),
    )
    data = data or dataset()
    old = services.evaluation.run(data, PROMPT, suite, before)
    services.evaluation.set_baseline("m", old.run_id, replace=True)
    new = services.evaluation.run(new_data or data, PROMPT, suite, after)
    found = services.evaluation.compare(new.run_id, "m")
    assert services.evaluation.comparisons(new.run_id) == [found]
    return found


def classified(found: Comparison) -> tuple[Verdict, Classification]:
    assert found.analysis
    return found.verdict, found.analysis.classification


# --- errors and exclusions ---------------------------------------------------


def test_errors_above_the_allowance_are_insufficient_data(services: Services) -> None:
    found = judge(services, provider(wrong=range(6)), provider(down=range(6)))
    assert classified(found) == (Verdict.INCONCLUSIVE, Classification.INSUFFICIENT_DATA)
    assert found.inconclusive_causes == ("execution_errors",)
    assert found.analysis and len(found.analysis.excluded) == 6


def test_errors_on_failing_cases_never_read_as_improvement(services: Services) -> None:
    allowing = RegressionPolicy(max_error_rate=0.5)
    found = judge(services, provider(wrong=range(6)), provider(down=range(6)), allowing)
    assert classified(found) == (Verdict.PASS, Classification.NO_MEANINGFUL_CHANGE)
    assert found.deltas[0].delta == 0 and found.analysis and found.analysis.paired_cases == 14
    assert any("6 case(s) excluded" in reason for reason in found.reasons)


def test_exclusions_block_a_real_looking_improvement(services: Services) -> None:
    allowing = RegressionPolicy(max_error_rate=0.5)
    one = dataset(first_category=20)  # one category: only the overall safeguards apply
    found = judge(services, provider(wrong=range(10)), provider(down=[19]), allowing, one)
    assert found.deltas[0].delta > 0.5
    assert found.analysis and found.analysis.metrics[0].adjusted_p_value < 0.05
    assert found.verdict is Verdict.PASS
    assert "warning: no improvement is claimed while cases are excluded" in found.reasons


def test_errors_that_could_hide_a_regression_are_inconclusive(services: Services) -> None:
    allowing = RegressionPolicy(max_error_rate=0.5)
    found = judge(services, provider(), provider(down=range(3)), allowing)
    assert found.verdict is Verdict.INCONCLUSIVE
    assert found.inconclusive_causes == ("excluded_cases",)
    assert found.analysis and found.analysis.metrics[0].worst_case_difference == -0.15


def test_one_allowed_error_within_tolerance_passes(services: Services) -> None:
    allowing = RegressionPolicy(max_error_rate=0.1)
    one = dataset(first_category=20)
    found = judge(services, provider(), provider(down=[0]), allowing, one)
    assert found.verdict is Verdict.PASS  # worst case is a 5% drop, which is allowed

    # the same error is 10% of a ten-case category
    found = judge(services, provider(), provider(down=[0]), allowing)
    assert found.verdict is Verdict.INCONCLUSIVE
    assert all(r.startswith("category 'a'") for r in found.reasons if not r.startswith("warn"))


@pytest.mark.parametrize("side", ["candidate", "both"])
def test_missing_results_are_never_compared(services: Services, side: str) -> None:
    policy = RegressionPolicy()
    stored = judge(services, provider(wrong=range(8)), provider())
    old = services.runs.get(stored.baseline_run_id)
    new = services.runs.get(stored.candidate_run_id)
    old_results = services.runs.results(old.run_id)
    new_results = services.runs.results(new.run_id)[1:]
    if side == "both":
        old_results = old_results[1:]
    found = compare(
        Baseline(name="m", run_id=old.run_id), old, new, old_results, new_results, policy,
        baseline_dataset=dataset(), candidate_dataset=dataset(),
    )  # fmt: skip
    assert classified(found) == (Verdict.INCONCLUSIVE, Classification.INSUFFICIENT_DATA)
    assert found.inconclusive_causes == ("missing_cases",)
    assert not found.deltas


def test_unmatched_case_ids_are_invalid(services: Services) -> None:
    stored = judge(services, provider(), provider())
    old = services.runs.get(stored.baseline_run_id)
    results = services.runs.results(old.run_id)
    foreign = [results[0].model_copy(update={"case_id": "zzz"}), *results[1:]]
    found = compare(
        Baseline(name="m", run_id=old.run_id), old, old, results, foreign, RegressionPolicy(),
        baseline_dataset=dataset(), candidate_dataset=dataset(),
    )  # fmt: skip
    assert classified(found) == (Verdict.INCONCLUSIVE, Classification.INVALID_COMPARISON)
    assert found.inconclusive_causes == ("invalid_results",)


def test_too_few_paired_cases(services: Services) -> None:
    allowing = RegressionPolicy(max_error_rate=0.5, min_cases=15)
    found = judge(services, provider(down=range(3)), provider(down=range(3, 6)), allowing)
    assert classified(found) == (Verdict.INCONCLUSIVE, Classification.INSUFFICIENT_DATA)
    assert found.inconclusive_causes == ("insufficient_data",)  # 17 per run, 14 paired


# --- size and evidence -------------------------------------------------------


def test_large_drop_without_significance_is_inconclusive(services: Services) -> None:
    found = judge(services, provider(), provider(wrong=range(5)))
    assert classified(found) == (Verdict.INCONCLUSIVE, Classification.INCONCLUSIVE)
    assert found.inconclusive_causes == ("not_significant",)
    assert found.deltas[0].delta == -0.25 and not found.deltas[0].regressed
    assert found.newly_failing == ("c000", "c001", "c002", "c003", "c004")
    assert any("p = 0.0625" in reason for reason in found.reasons)


def test_large_significant_drop_is_a_regression(services: Services) -> None:
    one = dataset(first_category=20)
    found = judge(services, provider(), provider(wrong=range(7)), data=one)
    assert classified(found) == (Verdict.REGRESSION, Classification.REGRESSION)
    assert all(delta.regressed for delta in found.deltas)
    # Six failures still confirm the pass rate (at alpha), not the evaluator (at alpha / 2).
    six = judge(services, provider(), provider(wrong=range(6)), data=one)
    assert classified(six) == (Verdict.REGRESSION, Classification.REGRESSION)
    assert [(d.metric == "pass_rate") is d.regressed for d in six.deltas] == [True] * 2


def test_significance_alone_is_not_a_regression(services: Services) -> None:
    tolerant = RegressionPolicy(max_pass_rate_drop=0.1, max_metric_drop=0.1)
    data = dataset(200, first_category=200)
    found = judge(services, provider(), provider(wrong=range(12)), tolerant, data)
    assert found.analysis and found.analysis.metrics[0].p_value < 0.001
    assert found.verdict is Verdict.PASS  # a 6% drop is inside the 10% tolerance


def test_significant_improvement(services: Services) -> None:
    found = judge(services, provider(wrong=range(6)), provider())
    assert classified(found) == (Verdict.IMPROVEMENT, Classification.SIGNIFICANT_IMPROVEMENT)


def test_rise_without_significance_is_not_an_improvement(services: Services) -> None:
    found = judge(services, provider(wrong=range(4)), provider())
    assert classified(found) == (Verdict.PASS, Classification.NO_MEANINGFUL_CHANGE)
    assert any("rise is not statistically significant" in r for r in found.reasons)


@pytest.mark.parametrize(("size", "warned"), [(16, True), (100, False)])
def test_no_observed_change(services: Services, size: int, warned: bool) -> None:
    data = dataset(size)
    found = judge(services, provider(), provider(), data=data)
    assert classified(found) == (Verdict.PASS, Classification.NO_MEANINGFUL_CHANGE)
    warnings = [r for r in found.reasons if "insufficient evidence" in r]
    assert bool(warnings) is warned
    if warned:
        assert "no case changed outcome" in warnings[0]
        assert "does not show that the candidate is equivalent" in warnings[0]


def test_offsetting_changes_warn_without_blocking(services: Services) -> None:
    one = dataset(first_category=20)
    found = judge(services, provider(wrong=range(10, 16)), provider(wrong=range(6)), data=one)
    assert classified(found) == (Verdict.PASS, Classification.NO_MEANINGFUL_CHANGE)
    assert found.inconclusive_causes == ()
    assert len(found.newly_failing) == len(found.newly_passing) == 6
    assert found.deltas[0].delta == 0
    warning = next(r for r in found.reasons if "offsetting changes" in r)
    assert "6 case(s) newly fail and 6 newly pass (60.0% of 20" in warning


def test_small_churn_is_reported_too(services: Services) -> None:
    found = judge(services, provider(wrong=[1]), provider(wrong=[2]))
    assert found.verdict is Verdict.PASS
    assert any("1 case(s) newly fail and 1 newly pass" in r for r in found.reasons)


# --- categories, compatibility and drift -------------------------------------


def test_a_category_collapse_fails_even_when_the_total_is_tolerable(services: Services) -> None:
    tolerant = RegressionPolicy(max_pass_rate_drop=0.1, max_metric_drop=0.1)
    data = dataset(100, first_category=8)
    found = judge(services, provider(), provider(wrong=range(8)), tolerant, data)
    assert found.verdict is Verdict.REGRESSION
    assert found.reasons[0].startswith("category 'a' fell from 100.0% to 0.0%")
    assert found.analysis
    a, b = found.analysis.categories
    # one Holm family: the evaluator and both categories
    assert (a.category, a.pairs, a.p_value) == ("a", 8, 2 / 2**8)
    assert a.adjusted_p_value == 2 * 3 * 2 / 2**8  # the family is tested at alpha / 2
    assert (b.difference, b.adjusted_p_value) == (0, 1)


def test_an_unconfirmed_drop_beyond_the_category_limit_is_inconclusive(
    services: Services,
) -> None:
    data = dataset(100, first_category=4)
    found = judge(services, provider(), provider(wrong=[0]), data=data)  # 25% of the category
    assert found.verdict is Verdict.INCONCLUSIVE
    assert found.reasons[0].startswith("category 'a' fell from 100.0% to 75.0%")


def test_a_smaller_category_drop_is_a_warning(services: Services) -> None:
    data = dataset(100, first_category=20)
    found = judge(services, provider(), provider(wrong=[0]), data=data)  # 5% of the category
    assert found.verdict is Verdict.PASS
    assert any(r.startswith("warning: category 'a' fell") for r in found.reasons)


def test_changed_dataset_is_invalid_and_summarised(services: Services) -> None:
    old = dataset()
    edited = old.cases[0].model_copy(update={"expected": "other"})
    added = TestCase(case_id="new", inputs={"n": 99}, expected="ok", category="c")
    new = DatasetVersion(name="d", cases=(edited, *old.cases[1:-1], added))
    found = judge(services, provider(), provider(), data=old, new_data=new)
    assert classified(found) == (Verdict.INCONCLUSIVE, Classification.INVALID_COMPARISON)
    assert found.inconclusive_causes == ("dataset_changed",)
    assert "dataset drift: 1 case(s) added, 1 removed, 1 changed" in found.reasons
    drift = found.analysis.drift if found.analysis else None
    assert drift and (drift.added, drift.removed, drift.changed) == (("new",), ("c019",), ("c000",))
    assert drift.candidate_categories == {"a": 10, "b": 9, "c": 1}
    assert not found.deltas and not found.newly_failing


def test_reordered_cases_are_not_drift() -> None:
    reordered = DatasetVersion(name="d", cases=tuple(reversed(dataset().cases)))
    assert summarize_drift(dataset(), reordered) is None


def test_reports_keep_their_format(services: Services, tmp_path: Path) -> None:
    found = judge(services, provider(), provider(wrong=range(6)))
    json_path, _ = write_reports(services, found.candidate_run_id, tmp_path, found)
    report = json.loads(json_path.read_text(encoding="utf-8"))
    assert sorted(report["comparison"]) == [
        "baseline_name", "baseline_run_id", "candidate_run_id", "deltas", "inconclusive_causes",
        "method", "newly_failing", "newly_passing", "policy", "reasons", "verdict",
    ]  # fmt: skip
    assert report["schema_version"] == 1


def test_comparisons_stored_before_this_change_still_load(services: Services) -> None:
    found = judge(services, provider(), provider())
    old = found.model_dump(mode="json", exclude={"analysis"}) | {"method": "threshold"}
    assert Comparison.model_validate(old).analysis is None


# --- command line ------------------------------------------------------------


def test_every_inconclusive_path_exits_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    golden = json.loads((ROOT / "datasets/golden/customer_support.json").read_text("utf-8"))
    baseline = json.loads((ROOT / "prompts/customer_classifier/baseline.json").read_text("utf-8"))
    lines = baseline["template"].split("\n")
    no_billing = baseline | {"template": "\n".join(x for x in lines if "- billing:" not in x)}
    (tmp_path / "weaker.json").write_text(json.dumps(no_billing), encoding="utf-8")
    fewer = golden | {"cases": golden["cases"][:-1]}
    (tmp_path / "fewer.json").write_text(json.dumps(fewer), encoding="utf-8")

    def cli(*extra: str, prompt: Path | None = None, data: Path | None = None) -> int:
        get_settings.cache_clear()
        return main(
            [
                "run",
                "--dataset", str(data or ROOT / "datasets/golden/customer_support.json"),
                "--suite", str(ROOT / "suites/customer_support.json"),
                "--prompt", str(prompt or ROOT / "prompts/customer_classifier/baseline.json"),
                "--report-dir", str(tmp_path / "reports"),
                *extra,
            ]
        )  # fmt: skip

    assert cli("--set-baseline", "main") == 0
    capsys.readouterr()

    # a large drop that is not significant
    assert cli("--baseline", "main", prompt=tmp_path / "weaker.json") == 2
    output = capsys.readouterr().out
    assert "VERDICT: INCONCLUSIVE" in output and "not statistically significant" in output
    run_id = output.split("run ", 1)[1].split()[0]
    assert main(["compare", "--run", run_id, "--baseline", "main",
                 "--report-dir", str(tmp_path / "reports")]) == 2  # fmt: skip

    # an inconclusive run is not saved as a baseline
    assert cli("--baseline", "main", "--set-baseline", "other",
               prompt=tmp_path / "weaker.json") == 2  # fmt: skip
    assert "baseline not saved" in capsys.readouterr().out

    # an incompatible comparison
    assert cli("--baseline", "main", data=tmp_path / "fewer.json") == 2
    assert "dataset drift: 0 case(s) added, 1 removed" in capsys.readouterr().out

    # execution errors, with and without a baseline
    monkeypatch.setenv("MAX_EVALUATION_REQUESTS", "5")
    assert cli() == 2
    assert cli("--baseline", "main") == 2
