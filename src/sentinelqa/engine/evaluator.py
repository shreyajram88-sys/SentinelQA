"""Deterministic evaluators. None of them calls a model."""

import builtins
import json
import math
import re
from abc import ABC, abstractmethod
from typing import Annotated, ClassVar, Literal, Self

from pydantic import Field, ValidationError, model_validator

from sentinelqa.core.exceptions import EvaluatorError
from sentinelqa.domain.base import FrozenModel, JsonObject, content_hash
from sentinelqa.domain.datasets import TestCase
from sentinelqa.domain.evaluation import EvaluatorSpec
from sentinelqa.domain.runs import EvaluatorRef, Score
from sentinelqa.engine.json_schema import check_schema, violation


class _Config(FrozenModel):
    pass


class Evaluator(ABC):
    """Bump `version` whenever behaviour changes, so old baselines are not compared blindly."""

    type: ClassVar[str]
    version: ClassVar[str] = "1"
    config_model: ClassVar[builtins.type[_Config]]

    def __init__(self, spec: EvaluatorSpec) -> None:
        try:
            self.config = self.config_model.model_validate(spec.model_dump()["config"])
        except ValidationError as exc:
            problems = "; ".join(f"{e['loc']}: {e['msg']}" for e in exc.errors())
            raise EvaluatorError(f"evaluator '{spec.id}': {problems}") from None
        self.ref = EvaluatorRef(
            evaluator_id=spec.id,
            version=f"{self.type}/{self.version}",
            config_hash=content_hash(self.config.model_dump(mode="json")),
        )

    def evaluate(self, output: str, case: TestCase) -> Score:
        passed, reason = self.check(output, case)
        return Score(
            evaluator=self.ref,
            value=1.0 if passed else 0.0,
            passed=passed,
            reason=reason,
            detail=None if passed else f"output was: {output[:500]}",
        )

    @abstractmethod
    def check(self, output: str, case: TestCase) -> tuple[bool, str]:
        """Return (passed, reason). The reason must not quote the output."""


def _expected(case: TestCase) -> str:
    if case.expected is None:
        raise EvaluatorError("case has no expected value")
    return case.expected


class ExactMatchConfig(_Config):
    case_sensitive: bool = True
    strip: bool = True


class ExactMatch(Evaluator):
    type = "exact_match"
    config_model = ExactMatchConfig
    config: ExactMatchConfig

    def check(self, output: str, case: TestCase) -> tuple[bool, str]:
        left, right = output, _expected(case)
        if self.config.strip:
            left, right = left.strip(), right.strip()
        if not self.config.case_sensitive:
            left, right = left.casefold(), right.casefold()
        ok = left == right
        return ok, "matches expected value" if ok else "differs from expected value"


Keyword = Annotated[str, Field(min_length=1)]


class ContainsConfig(_Config):
    # no keywords and nothing forbidden means: use the case's expected value
    keywords: tuple[Keyword, ...] = ()
    forbidden: tuple[Keyword, ...] = ()
    mode: Literal["all", "any"] = "all"
    case_sensitive: bool = False


class Contains(Evaluator):
    type = "contains"
    config_model = ContainsConfig
    config: ContainsConfig

    def check(self, output: str, case: TestCase) -> tuple[bool, str]:
        fold = (lambda s: s) if self.config.case_sensitive else str.casefold
        text = fold(output)
        banned = sum(fold(word) in text for word in self.config.forbidden)
        if banned:
            return False, f"contains {banned} forbidden keyword(s)"
        keywords = self.config.keywords
        if not keywords and not self.config.forbidden:
            keywords = (_expected(case),)
            if not keywords[0]:
                raise EvaluatorError("expected value is empty, so any output would match")
        if not keywords:
            return True, "no forbidden keywords"
        hits = sum(fold(word) in text for word in keywords)
        ok = hits == len(keywords) if self.config.mode == "all" else hits > 0
        return ok, f"found {hits} of {len(keywords)} required keyword(s), mode {self.config.mode}"


class RegexConfig(_Config):
    pattern: str
    full_match: bool = False
    ignore_case: bool = False


class Regex(Evaluator):
    type = "regex"
    config_model = RegexConfig
    config: RegexConfig

    def __init__(self, spec: EvaluatorSpec) -> None:
        super().__init__(spec)
        try:
            flags = re.IGNORECASE if self.config.ignore_case else 0
            self._pattern = re.compile(self.config.pattern, flags)
        except re.error:
            raise EvaluatorError(f"evaluator '{spec.id}': invalid regular expression") from None

    def check(self, output: str, case: TestCase) -> tuple[bool, str]:
        match = (
            self._pattern.fullmatch(output.strip())
            if self.config.full_match
            else self._pattern.search(output)
        )
        return bool(match), "matches pattern" if match else "does not match pattern"


class JsonSchemaConfig(_Config):
    json_schema: JsonObject = Field(alias="schema")


class JsonSchema(Evaluator):
    type = "json_schema"
    config_model = JsonSchemaConfig
    config: JsonSchemaConfig

    def __init__(self, spec: EvaluatorSpec) -> None:
        super().__init__(spec)
        self._schema = self.config.model_dump(mode="json")["json_schema"]
        check_schema(self._schema)

    def check(self, output: str, case: TestCase) -> tuple[bool, str]:
        try:
            value = json.loads(output, parse_constant=_reject_constant)
        except (ValueError, RecursionError):
            return False, "output is not valid JSON"
        found = violation(value, self._schema)
        return found is None, found or "satisfies schema"


def _reject_constant(_: str) -> None:
    raise ValueError("NaN and Infinity are not JSON")


class NumericConfig(_Config):
    abs_tolerance: float = Field(default=0.0, ge=0)
    rel_tolerance: float = Field(default=0.0, ge=0)


class NumericTolerance(Evaluator):
    type = "numeric_tolerance"
    config_model = NumericConfig
    config: NumericConfig

    def check(self, output: str, case: TestCase) -> tuple[bool, str]:
        expected = _number(_expected(case))
        if expected is None:
            raise EvaluatorError("expected value is not a finite number")
        actual = _number(output)
        if actual is None:
            return False, "output is not a finite number"
        ok = math.isclose(
            actual, expected,
            abs_tol=self.config.abs_tolerance, rel_tol=self.config.rel_tolerance,
        )  # fmt: skip
        return ok, "within tolerance" if ok else "outside tolerance"


def _number(text: str) -> float | None:
    if "_" in text:  # float() accepts 1_000; an answer should not
        return None
    try:
        value = float(text.strip())
    except ValueError:
        return None
    return value if math.isfinite(value) else None


class LengthConfig(_Config):
    min_chars: int | None = Field(default=None, ge=0)
    max_chars: int | None = Field(default=None, ge=0)
    min_words: int | None = Field(default=None, ge=0)
    max_words: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def usable(self) -> Self:
        if all(value is None for value in self.model_dump().values()):
            raise ValueError("at least one length limit is required")
        for low, high in ((self.min_chars, self.max_chars), (self.min_words, self.max_words)):
            if low is not None and high is not None and low > high:
                raise ValueError("a minimum exceeds its maximum")
        return self


class Length(Evaluator):
    type = "length"
    config_model = LengthConfig
    config: LengthConfig

    def check(self, output: str, case: TestCase) -> tuple[bool, str]:
        c = self.config
        for unit, size, low, high in (
            ("characters", len(output), c.min_chars, c.max_chars),
            ("words", len(output.split()), c.min_words, c.max_words),
        ):
            if low is not None and size < low:
                return False, f"fewer than {low} {unit}"
            if high is not None and size > high:
                return False, f"more than {high} {unit}"
        return True, "within length limits"


EVALUATORS: dict[str, type[Evaluator]] = {
    cls.type: cls for cls in (ExactMatch, Contains, Regex, JsonSchema, NumericTolerance, Length)
}


def build_evaluators(specs: tuple[EvaluatorSpec, ...]) -> tuple[Evaluator, ...]:
    built = []
    for spec in specs:
        if spec.type not in EVALUATORS:
            raise EvaluatorError(f"unknown evaluator type: {spec.type}")
        built.append(EVALUATORS[spec.type](spec))
    return tuple(built)
