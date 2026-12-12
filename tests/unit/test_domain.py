import pytest
from pydantic import ValidationError

from sentinelqa.core.exceptions import PromptRenderError
from sentinelqa.core.security import redact_secret_fields
from sentinelqa.domain.datasets import DatasetVersion, TestCase
from sentinelqa.domain.prompts import PromptVersion


def case(case_id: str, text: str = "hi") -> TestCase:
    return TestCase(case_id=case_id, inputs={"text": text, "nested": {"items": [1, 2]}})


def test_dataset_hash_ignores_case_order_but_not_content() -> None:
    a, b = case("a"), case("b")
    original = DatasetVersion(name="d", cases=(a, b))
    assert original.content_hash == DatasetVersion(name="d", cases=(b, a)).content_hash
    changed = DatasetVersion(name="d", cases=(a, case("b", "bye")))
    assert original.content_hash != changed.content_hash


def test_dataset_is_deeply_immutable() -> None:
    item = case("a")
    with pytest.raises(TypeError):
        item.inputs["text"] = "changed"
    nested = item.inputs["nested"]
    assert isinstance(nested, dict)
    with pytest.raises(TypeError):
        nested.update(items=[])
    assert isinstance(nested["items"], tuple)
    assert item.model_dump(mode="json")["inputs"]["nested"] == {"items": [1, 2]}


def test_dataset_rejects_duplicate_ids_and_empty_sets() -> None:
    with pytest.raises(ValidationError):
        DatasetVersion(name="d", cases=(case("a"), case("a")))
    with pytest.raises(ValidationError):
        DatasetVersion(name="d", cases=())


def test_prompt_renders_only_named_placeholders() -> None:
    prompt = PromptVersion(name="p", template="Classify {{ text }} {not_a_var} {{a.b}}")
    assert prompt.variables == {"text"}
    assert prompt.render({"text": "x"}) == "Classify x {not_a_var} {{a.b}}"
    with pytest.raises(PromptRenderError, match="text"):
        prompt.render({})


def test_prompt_hash_tracks_content_not_name() -> None:
    first = PromptVersion(name="a", template="t")
    assert first.content_hash == PromptVersion(name="b", template="t").content_hash
    assert first.content_hash != PromptVersion(name="a", template="t", system="s").content_hash


def test_secret_fields_are_masked() -> None:
    assert redact_secret_fields({"API_KEY": "x", "name": "y"}) == {
        "API_KEY": "[REDACTED]",
        "name": "y",
    }


def test_non_string_inputs_render_as_json() -> None:
    item = TestCase(case_id="a", inputs={"v": [1, 2], "b": True, "n": None, "o": {"k": "é"}})
    prompt = PromptVersion(name="p", template="{{v}}|{{b}}|{{n}}|{{o}}")
    assert prompt.render(item.inputs) == '[1, 2]|true|null|{"k": "é"}'


def test_system_prompt_cannot_hold_placeholders() -> None:
    with pytest.raises(ValidationError, match="system prompt"):
        PromptVersion(name="p", template="t", system="Answer {{question}}")
