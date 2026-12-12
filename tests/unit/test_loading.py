import json
from pathlib import Path
from typing import Any

import pytest

from sentinelqa.core.exceptions import LoadError
from sentinelqa.loading import load_dataset, load_prompt, load_suite

CASE = {"case_id": "a", "inputs": {"text": "hi"}, "expected": "x"}


def write(path: Path, content: Any) -> Path:
    path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
    return path


def test_loads_json_and_jsonl_to_the_same_content(tmp_path: Path) -> None:
    whole = load_dataset(write(tmp_path / "d.json", {"name": "d", "version": "2", "cases": [CASE]}))
    header = json.dumps({"_dataset": {"name": "d", "version": "2", "metadata": {"o": "me"}}})
    lines = load_dataset(write(tmp_path / "x.jsonl", f"{header}\n\n{json.dumps(CASE)}\n"))
    assert lines.content_hash == whole.content_hash
    assert (lines.name, lines.version, lines.metadata) == ("d", "2", {"o": "me"})


def test_jsonl_without_header_uses_the_file_name_and_accepts_a_bom(tmp_path: Path) -> None:
    path = tmp_path / "tickets.jsonl"
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps(CASE).encode())
    assert load_dataset(path).name == "tickets"


def test_content_changes_the_hash(tmp_path: Path) -> None:
    first = load_dataset(write(tmp_path / "a.json", {"name": "d", "cases": [CASE]}))
    changed = {**CASE, "expected": "y"}
    second = load_dataset(write(tmp_path / "b.json", {"name": "d", "cases": [changed]}))
    assert first.content_hash != second.content_hash


@pytest.mark.parametrize(
    ("name", "content", "message"),
    [
        ("d.json", "{not json", "invalid JSON"),
        ("d.json", {"name": "d"}, "cases"),
        ("d.json", {"name": "d", "cases": []}, "cases"),
        ("d.json", {"name": "d", "cases": [{"inputs": {}}]}, "case_id"),
        ("d.json", {"name": "d", "cases": [{"case_id": "a"}]}, "inputs"),
        ("d.json", {"name": "d", "cases": [{**CASE, "expected": 5}]}, "expected"),
        ("d.json", {"name": "d", "cases": [{**CASE, "typo": 1}]}, "typo"),
        ("d.json", {"name": "d", "cases": [CASE, CASE]}, "unique"),
        ("d.json", '{"name": "d", "name": "e", "cases": []}', "repeats a key"),
        ("d.json", '{"name": "d", "cases": NaN}', "not valid JSON"),
        ("d.jsonl", f"{json.dumps(CASE)}\nbroken", ":2"),
        ("d.jsonl", f"{json.dumps(CASE)}\n{json.dumps(CASE)}", "repeats line 1"),
        ("d.jsonl", f'{json.dumps(CASE)}\n{{"_dataset": {{}}}}', "header"),
        ("d.jsonl", '{"_dataset": {"cases": []}}', "cannot contain cases"),
        ("d.jsonl", "", "cases"),
        ("d.csv", "a,b", "must be .json or .jsonl"),
    ],
)
def test_malformed_datasets_are_rejected(
    tmp_path: Path, name: str, content: Any, message: str
) -> None:
    with pytest.raises(LoadError, match=message):
        load_dataset(write(tmp_path / name, content))


def test_errors_do_not_echo_values(tmp_path: Path) -> None:
    bad = {"name": "d", "cases": [{**CASE, "expected": ["SECRET"]}]}
    with pytest.raises(LoadError) as caught:
        load_dataset(write(tmp_path / "d.json", bad))
    assert "SECRET" not in str(caught.value)
    with pytest.raises(LoadError, match="cannot read"):
        load_dataset(tmp_path / "missing.json")


def test_prompt_versions_are_traceable(tmp_path: Path) -> None:
    base = {"name": "p", "version": "1", "template": 'Reply like {"a": {"b": 1}} to {{text}}'}
    first = load_prompt(write(tmp_path / "1.json", base))
    relabelled = load_prompt(write(tmp_path / "2.json", {**base, "version": "2"}))
    edited = load_prompt(write(tmp_path / "3.json", {**base, "template": "new {{text}}"}))
    assert first.version == "1"
    assert first.content_hash == relabelled.content_hash != edited.content_hash


@pytest.mark.parametrize("template", ["hello {{ name", "{{a.b}}", ""])
def test_invalid_prompts_are_rejected(tmp_path: Path, template: str) -> None:
    with pytest.raises(LoadError):
        load_prompt(write(tmp_path / "p.json", {"name": "p", "template": template}))


@pytest.mark.parametrize(
    "change",
    [
        {"evaluators": []},
        {"evaluators": [{"id": "pass_rate", "type": "length"}]},
        {"evaluators": [{"id": "a", "type": "length"}, {"id": "a", "type": "length"}]},
        {"policy": {"metric_max_drop": {"nope": 0.1}}},
        {"policy": {"metric_max_drop": {"a": 7}}},
        {"policy": {"max_pass_rate_drop": 2}},
        {"policy": {"typo": 1}},
    ],
)
def test_invalid_suites_are_rejected(tmp_path: Path, change: dict[str, Any]) -> None:
    suite = {"name": "s", "evaluators": [{"id": "a", "type": "length"}], **change}
    with pytest.raises(LoadError):
        load_suite(write(tmp_path / "s.json", suite))
