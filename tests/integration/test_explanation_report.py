"""The explanation inside real written reports, and the unchanged rest of the format."""

import json
from pathlib import Path
from typing import Any

import pytest
from test_classification import PROMPT, dataset, judge, provider

from sentinelqa.core.config import Settings
from sentinelqa.domain.evaluation import EvaluationSuite, EvaluatorSpec, RegressionPolicy
from sentinelqa.domain.generation import GenerationRequest, GenerationResult
from sentinelqa.providers.mock_provider import MockProvider
from sentinelqa.providers.resilient import ResilientProvider
from sentinelqa.workflows import open_services, write_reports

OLD_TOP_LEVEL = ["schema_version", "method_note", "run", "cases", "comparison", "baseline"]
OLD_COMPARISON = [
    "baseline_name", "baseline_run_id", "candidate_run_id", "deltas", "inconclusive_causes",
    "method", "newly_failing", "newly_passing", "policy", "reasons", "verdict",
]  # fmt: skip


@pytest.fixture
def services(settings: Settings) -> Any:
    opened = open_services(settings)
    yield opened
    opened.close()


def written(services: Any, comparison: Any, directory: Path) -> tuple[str, dict[str, Any]]:
    path, _ = write_reports(services, comparison.candidate_run_id, directory, comparison)
    text = path.read_text("utf-8")
    return text, json.loads(text)


def test_the_section_is_added_and_nothing_else_moves(services: Any, tmp_path: Path) -> None:
    found = judge(services, provider(), provider(wrong=range(7)))
    text, report = written(services, found, tmp_path)
    assert list(report) == [*OLD_TOP_LEVEL, "explanation"]
    assert sorted(report["comparison"]) == OLD_COMPARISON
    assert report["comparison"] == found.model_dump(mode="json", exclude={"analysis"})
    assert report["schema_version"] == 1
    explanation = report["explanation"]
    assert explanation["verdict"] == report["comparison"]["verdict"] == "regression"
    assert [r["text"] for r in explanation["reasons"]] == report["comparison"]["reasons"]
    again, _ = written(services, found, tmp_path / "again")
    assert again == text  # the same stored data gives the same bytes


def test_an_invalid_comparison_is_explained(services: Any, tmp_path: Path) -> None:
    found = judge(services, provider(), provider(), data=dataset(100), new_data=dataset(101))
    _, report = written(services, found, tmp_path)
    explanation = report["explanation"]
    assert explanation["verdict"] == "inconclusive"
    assert explanation["classification"] == "invalid_comparison"
    assert explanation["causes"] == [{"code": "dataset_changed", "label": "the dataset changed"}]
    assert explanation["metrics"] == [] and explanation["metrics_evaluated"] is False


def test_a_report_without_a_comparison_says_so(services: Any, tmp_path: Path) -> None:
    found = judge(services, provider(), provider())
    path, _ = write_reports(services, found.candidate_run_id, tmp_path)
    report = json.loads(path.read_text("utf-8"))
    assert report["comparison"] is None
    assert report["explanation"]["compared"] is False
    assert report["explanation"]["verdict"] is None


def test_the_section_adds_no_response_content(settings: Settings, tmp_path: Path) -> None:
    marker = "PRIVATE-OUTPUT-7f3a"
    leaky = ResilientProvider(MockProvider(response=marker))
    stored = open_services(settings.model_copy(update={"store_response_content": True}))
    try:
        found = judge(stored, provider(), leaky)
        text, report = written(stored, found, tmp_path)
    finally:
        stored.close()
    assert report["explanation"]["verdict"] == "regression"
    assert marker in text  # stored responses are still listed with the cases, as before
    assert marker not in json.dumps(report["explanation"])
    assert marker not in json.dumps(report["comparison"])


def test_categories_and_unchanged_datasets_in_a_written_report(
    services: Any, tmp_path: Path
) -> None:
    found = judge(services, provider(), provider(wrong=range(7)))
    _, report = written(services, found, tmp_path)
    explanation = report["explanation"]
    assert found.analysis
    assert [c["name"] for c in explanation["categories"]["items"]] == [
        c.category for c in found.analysis.categories
    ]
    assert explanation["categories"]["status"] == "evaluated"
    assert explanation["drift"] == {
        "status": "unchanged",
        "added": None,
        "removed": None,
        "changed": None,
        "category_counts": None,
    }


def test_a_changed_dataset_is_listed_in_a_written_report(services: Any, tmp_path: Path) -> None:
    data = dataset(20)
    first, second, *others = data.cases
    edited = second.model_copy(update={"expected": "other"})
    added = first.model_copy(update={"case_id": "extra", "category": "c"})
    after = data.model_copy(update={"cases": (edited, *others, added)})
    found = judge(services, provider(), provider(), data=data, new_data=after)
    _, report = written(services, found, tmp_path)
    explanation = report["explanation"]
    assert explanation["classification"] == "invalid_comparison"
    drift = explanation["drift"]
    assert drift["status"] == "changed"
    assert (drift["added"], drift["removed"], drift["changed"]) == (["extra"], ["c000"], ["c001"])
    assert drift["category_counts"] == {
        "baseline": {"a": 10, "b": 10},
        "candidate": {"a": 9, "b": 10, "c": 1},
    }
    assert explanation["categories"] == {
        "status": "not_evaluated",
        "reason": "comparison_stopped",
        "items": [],
    }


def test_a_report_without_a_comparison_has_no_categories_or_drift(
    services: Any, tmp_path: Path
) -> None:
    found = judge(services, provider(), provider())
    path, _ = write_reports(services, found.candidate_run_id, tmp_path)
    explanation = json.loads(path.read_text("utf-8"))["explanation"]
    assert explanation["categories"]["reason"] == "not_compared"
    assert explanation["drift"]["status"] == "not_compared"


def test_exclusions_in_a_written_report(services: Any, tmp_path: Path) -> None:
    tolerant = RegressionPolicy(max_error_rate=0.5)
    found = judge(services, provider(), provider(down=[0, 1]), tolerant)
    text, report = written(services, found, tmp_path)
    block = report["explanation"]["exclusions"]
    assert block["status"] == "evaluated"
    assert (block["paired"], block["total"], block["previously_passing_now_excluded"]) == (18, 2, 2)
    assert [item["case_id"] for item in block["items"]] == ["c000", "c001"]
    assert {item["candidate"] for item in block["items"]} == {"errored"}
    assert "down" not in json.dumps(block)  # no error message
    assert report["schema_version"] == 1
    assert sorted(report["comparison"]) == OLD_COMPARISON
    again, _ = written(services, found, tmp_path / "again")
    assert again == text


def test_a_dataset_change_leaves_exclusions_not_evaluated(services: Any, tmp_path: Path) -> None:
    found = judge(services, provider(), provider(), data=dataset(100), new_data=dataset(101))
    _, report = written(services, found, tmp_path)
    block = report["explanation"]["exclusions"]
    assert (block["status"], block["reason"]) == ("not_evaluated", "invalid_comparison")
    assert block["total"] is None and block["items"] is None


def test_errors_of_both_runs_come_from_their_stored_results(services: Any, tmp_path: Path) -> None:
    tolerant = RegressionPolicy(max_error_rate=0.5)
    found = judge(services, provider(down=[0]), provider(down=[1, 2]), tolerant)
    text, report = written(services, found, tmp_path)
    block = report["explanation"]["errors"]
    for name, ids in (("baseline", ["c000"]), ("candidate", ["c001", "c002"])):
        assert block[name] == {
            "status": "evaluated",
            "reason": None,
            "run_status": "completed",
            "recorded_cases": 20,
            "errored_cases": len(ids),
            "by_cause": [{"cause": "provider:server", "total": len(ids), "case_ids": ids}],
            "evaluator_failures": [],
        }
    assert "down" not in json.dumps(block)
    again, _ = written(services, found, tmp_path / "again")
    assert again == text


def test_render_exception_and_evaluator_errors_in_a_written_report(
    services: Any, tmp_path: Path
) -> None:
    marker = "SECRET-91be"

    def respond(request: GenerationRequest) -> str:
        if request.messages[-1].content == "1":
            raise RuntimeError(f"invalid_request {marker}")
        return "ok"

    base = dataset(4)
    unrenderable, raising, unscorable, fine = base.cases
    cases = (
        unrenderable.model_copy(update={"inputs": {"other": 0}}),
        raising,
        unscorable.model_copy(update={"expected": None}),
        fine,
    )
    suite = EvaluationSuite(
        name="s",
        evaluators=(
            EvaluatorSpec(id="second", type="exact_match"),
            EvaluatorSpec(id="first", type="exact_match"),
        ),
    )
    run = services.evaluation.run(
        base.model_copy(update={"cases": cases}),
        PROMPT,
        suite,
        ResilientProvider(MockProvider(responder=respond), max_retries=0),
    )
    path, _ = write_reports(services, run.run_id, tmp_path)
    block = json.loads(path.read_text("utf-8"))["explanation"]["errors"]
    assert block["candidate"]["by_cause"] == [
        {"cause": "evaluator", "total": 1, "case_ids": ["c002"]},
        {"cause": "prompt_render", "total": 1, "case_ids": ["c000"]},
        {"cause": "provider:unknown", "total": 1, "case_ids": ["c001"]},
    ]
    assert block["candidate"]["evaluator_failures"] == [
        {"evaluator": "first", "total": 1, "case_ids": ["c002"]},
        {"evaluator": "second", "total": 1, "case_ids": ["c002"]},
    ]
    assert block["baseline"]["reason"] == "not_compared"
    assert marker not in json.dumps(block)


def test_a_run_that_failed_part_way_lists_only_its_recorded_results(
    services: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = services.runs.record
    seen: list[str] = []

    def record(run_id: str, result: Any) -> None:
        if len(seen) == 3:
            raise RuntimeError("storage gave up")
        seen.append(run_id)
        original(run_id, result)

    monkeypatch.setattr(services.runs, "record", record)
    with pytest.raises(RuntimeError):
        judge(services, provider(down=[0]), provider())
    path, _ = write_reports(services, seen[0], tmp_path)
    block = json.loads(path.read_text("utf-8"))["explanation"]["errors"]["candidate"]
    assert (block["status"], block["run_status"]) == ("evaluated", "failed")
    assert (block["recorded_cases"], block["errored_cases"]) == (3, 1)


class Timed(MockProvider):
    """The mock, reporting a fixed latency so that there is something to measure."""

    def generate(self, request: GenerationRequest) -> GenerationResult:
        return super().generate(request).model_copy(update={"latency_ms": 7.0})


def test_measured_latency_and_cache_hits_in_written_reports(services: Any, tmp_path: Path) -> None:
    timed = ResilientProvider(Timed(response="ok"), cache_size=100)
    gates = RegressionPolicy(max_relative_increase={"latency_ms": 0.1, "total_tokens": 0.1})
    found = judge(services, timed, timed, gates)  # the second run is answered from the cache
    text, report = written(services, found, tmp_path)
    measurements = report["explanation"]["measurements"]
    totals = measurements["run_totals"]
    assert totals["baseline"]["latency"] == {
        "mean_ms": 7.0,
        "basis": "uncached_successful_calls",
        "reason": None,
    }
    assert totals["candidate"]["latency"] == {
        "mean_ms": None,
        "basis": "unavailable",
        "reason": "not_stored",
    }
    assert totals["latency_comparable"] is False
    assert totals["candidate"]["tokens"]["total"] == totals["baseline"]["tokens"]["total"] > 0
    assert [(g["metric"], g["status"]) for g in measurements["gates"]] == [
        ("latency_ms", "no_measurement"),
        ("total_tokens", "no_measurement"),  # fewer pairs than the engine requires
    ]
    assert found.analysis
    assert [g["outcome"] for g in measurements["gates"]] == [
        m.outcome for m in found.analysis.measurements
    ]
    assert {(c["cached"], c["latency_ms"], c["measured_latency_ms"]) for c in report["cases"]} == {
        (True, 0.0, None)
    }
    again, _ = written(services, found, tmp_path / "again")
    assert again == text
    path, _ = write_reports(services, found.baseline_run_id, tmp_path / "old")
    cases = json.loads(path.read_text("utf-8"))["cases"]
    assert {(c["cached"], c["latency_ms"], c["measured_latency_ms"]) for c in cases} == {
        (False, 7.0, 7.0)
    }


def test_two_uncached_runs_have_comparable_latency(services: Any, tmp_path: Path) -> None:
    found = judge(services, ResilientProvider(Timed(response="ok")), ResilientProvider(Timed()))
    _, report = written(services, found, tmp_path)
    measurements = report["explanation"]["measurements"]
    assert measurements["status"] == "not_configured"
    assert measurements["run_totals"]["latency_comparable"] is True
    assert report["schema_version"] == 1
