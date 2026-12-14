"""The explanation inside real written reports, and the unchanged rest of the format."""

import json
from pathlib import Path
from typing import Any

import pytest
from test_classification import dataset, judge, provider

from sentinelqa.core.config import Settings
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
