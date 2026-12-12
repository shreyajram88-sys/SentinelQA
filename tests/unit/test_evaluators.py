from typing import Any

import pytest

from sentinelqa.core.exceptions import EvaluatorError
from sentinelqa.domain.datasets import TestCase
from sentinelqa.domain.evaluation import EvaluatorSpec
from sentinelqa.engine.evaluator import Evaluator, build_evaluators


def make(kind: str, **config: Any) -> Evaluator:
    return build_evaluators((EvaluatorSpec(id="m", type=kind, config=config),))[0]


def passed(evaluator: Evaluator, output: str, expected: str | None = None) -> bool | None:
    return evaluator.evaluate(output, TestCase(case_id="c", inputs={}, expected=expected)).passed


def test_exact_match() -> None:
    assert passed(make("exact_match"), "  yes \n", "yes")
    assert not passed(make("exact_match"), "Yes", "yes")
    assert passed(make("exact_match", case_sensitive=False), "Yes", "yes")
    assert not passed(make("exact_match", strip=False), "yes ", "yes")
    assert not passed(make("exact_match"), "", "yes")


def test_contains_keywords() -> None:
    both = make("contains", keywords=["refund", "days"])
    assert passed(both, "REFUND within 5 days")
    assert not passed(both, "refund soon")
    assert passed(make("contains", keywords=["refund", "days"], mode="any"), "refund soon")
    assert passed(make("contains"), "the answer is 42", "42")
    banned = make("contains", forbidden=["password"])
    assert passed(banned, "safe")
    assert not passed(banned, "your Password is x")
    assert not passed(make("contains", keywords=["A"], case_sensitive=True), "a")


def test_regex() -> None:
    assert passed(make("regex", pattern=r"\d{3}"), "id 123 ok")
    assert not passed(make("regex", pattern=r"\d{3}", full_match=True), "id 123")
    assert passed(make("regex", pattern="yes", full_match=True, ignore_case=True), " YES ")


SCHEMA = {
    "type": "object",
    "required": ["label", "score"],
    "additionalProperties": False,
    "properties": {
        "label": {"enum": ["a", "b"]},
        "score": {"type": "number", "minimum": 0, "maximum": 1},
        "tags": {"type": "array", "minItems": 1, "maxItems": 2, "items": {"type": "string"}},
        "note": {"type": ["string", "null"], "minLength": 2, "maxLength": 3, "pattern": "^x"},
        "kind": {"const": 1},
        "count": {"type": "integer"},
    },
}


def test_json_schema_accepts_valid_output() -> None:
    evaluator = make("json_schema", schema=SCHEMA)
    assert passed(evaluator, '{"label":"a","score":0.5,"tags":["t"],"note":null,"kind":1.0}')


@pytest.mark.parametrize(
    "output",
    [
        "not json",
        "[1]",
        '{"label":"a"}',
        '{"label":"c","score":0}',
        '{"label":"a","score":true}',
        '{"label":"a","score":2}',
        '{"label":"a","score":-1}',
        '{"label":"a","score":NaN}',
        '{"label":"a","score":0,"extra":1}',
        '{"label":"a","score":0,"tags":[]}',
        '{"label":"a","score":0,"tags":["a","b","c"]}',
        '{"label":"a","score":0,"tags":[1]}',
        '{"label":"a","score":0,"note":"x"}',
        '{"label":"a","score":0,"note":"xxxx"}',
        '{"label":"a","score":0,"note":"yy"}',
        '{"label":"a","score":0,"kind":true}',
        '{"label":"a","score":0,"count":1.5}',
    ],
)
def test_json_schema_rejects_invalid_output(output: str) -> None:
    assert not passed(make("json_schema", schema=SCHEMA), output)


def test_json_schema_reasons_never_quote_output() -> None:
    score = make("json_schema", schema={"additionalProperties": {"type": "integer"}}).evaluate(
        '{"SECRET": "SECRET"}', TestCase(case_id="c", inputs={})
    )
    assert not score.passed and "SECRET" not in score.reason


@pytest.mark.parametrize(
    "schema",
    [
        {"anyOf": []},
        {"type": "text"},
        {"pattern": "("},
        {"properties": []},
        {"required": "a"},
        {"enum": "a"},
        {"minimum": "1"},
        {"items": {"format": "email"}},
    ],
)
def test_unsupported_or_malformed_schemas_are_rejected(schema: dict[str, Any]) -> None:
    with pytest.raises(EvaluatorError):
        make("json_schema", schema=schema)


def test_numeric_tolerance() -> None:
    close = make("numeric_tolerance", abs_tolerance=0.1)
    assert passed(close, " 10.05 ", "10")
    assert not passed(close, "10.2", "10")
    assert passed(make("numeric_tolerance", rel_tolerance=0.1), "109", "100")
    for output in ("ten", "nan", "inf", ""):
        assert not passed(close, output, "10")
    with pytest.raises(EvaluatorError):
        passed(close, "1", "ten")


def test_length_limits() -> None:
    evaluator = make("length", min_chars=2, max_chars=10, min_words=1, max_words=2)
    assert passed(evaluator, "ab cd")
    for output in ("a", "abcdefghijk", "a b c", "  "):
        assert not passed(evaluator, output)


@pytest.mark.parametrize(
    ("kind", "config"),
    [
        ("nope", {}),
        ("exact_match", {"typo": 1}),
        ("regex", {"pattern": "("}),
        ("length", {}),
        ("length", {"min_chars": 3, "max_chars": 1}),
        ("numeric_tolerance", {"abs_tolerance": -1}),
    ],
)
def test_invalid_configuration_fails_early(kind: str, config: dict[str, Any]) -> None:
    with pytest.raises(EvaluatorError):
        make(kind, **config)


def test_identity_tracks_configuration() -> None:
    assert make("length", max_words=1).ref == make("length", max_words=1).ref
    assert make("length", max_words=1).ref != make("length", max_words=2).ref


def test_failure_detail_is_separate_from_reason() -> None:
    score = make("exact_match").evaluate("SECRET", TestCase(case_id="c", inputs={}, expected="a"))
    assert "SECRET" not in score.reason
    assert score.detail and "SECRET" in score.detail


def test_empty_values_cannot_match_everything() -> None:
    for config in ({"keywords": [""]}, {"forbidden": [""]}):
        with pytest.raises(EvaluatorError):
            make("contains", **config)
    with pytest.raises(EvaluatorError, match="empty"):
        passed(make("contains"), "anything", "")


def test_underscored_numbers_and_huge_integers() -> None:
    assert not passed(make("numeric_tolerance"), "1_000", "1000")
    assert passed(make("json_schema", schema={"type": "integer"}), "1" + "0" * 400)


def test_non_string_schema_type_is_rejected() -> None:
    with pytest.raises(EvaluatorError):
        make("json_schema", schema={"type": {}})
