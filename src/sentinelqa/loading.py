"""Strict loading of dataset, prompt and suite files. Nothing is silently skipped."""

import json
from pathlib import Path
from typing import Any, NoReturn

from pydantic import BaseModel, ValidationError

from sentinelqa.core.exceptions import LoadError
from sentinelqa.domain.baseline_file import BaselineFile
from sentinelqa.domain.datasets import DatasetVersion, TestCase
from sentinelqa.domain.evaluation import EvaluationSuite
from sentinelqa.domain.prompts import PromptVersion

_HEADER = "_dataset"


def load_dataset(path: Path) -> DatasetVersion:
    """Load `.json` (one object with `cases`) or `.jsonl` (one case per line).

    A JSONL file may start with `{"_dataset": {...}}` giving name, version and metadata;
    otherwise the file name is the dataset name. Blank lines are ignored.
    """
    if path.suffix == ".json":
        return _validate(DatasetVersion, _parse(_read(path), str(path)), str(path))
    if path.suffix != ".jsonl":
        raise LoadError(f"{path}: datasets must be .json or .jsonl files")
    header: dict[str, Any] = {"name": path.stem}
    cases: list[TestCase] = []
    seen: dict[str, int] = {}
    records = 0
    for number, line in enumerate(_read(path).split("\n"), 1):
        if not line.strip():
            continue
        where = f"{path}:{number}"
        record = _parse(line, where)
        records += 1
        if isinstance(record, dict) and _HEADER in record:
            if records != 1 or set(record) != {_HEADER} or not isinstance(record[_HEADER], dict):
                raise LoadError(f"{where}: the _dataset header must be a lone first record")
            if "cases" in record[_HEADER]:
                raise LoadError(f"{where}: the header cannot contain cases")
            header.update(record[_HEADER])
            continue
        case = _validate(TestCase, record, where)
        if case.case_id in seen:
            raise LoadError(f"{where}: case_id repeats line {seen[case.case_id]}")
        seen[case.case_id] = number
        cases.append(case)
    return _validate(DatasetVersion, {**header, "cases": cases}, str(path))


def load_prompt(path: Path) -> PromptVersion:
    prompt = _validate(PromptVersion, _parse(_read(path), str(path)), str(path))
    leftover = prompt.render(dict.fromkeys(prompt.variables, ""))
    if "{{" in leftover:  # "}}" alone is normal in JSON examples
        raise LoadError(f"{path}: template has a malformed {{{{placeholder}}}}")
    return prompt


def load_suite(path: Path) -> EvaluationSuite:
    return _validate(EvaluationSuite, _parse(_read(path), str(path)), str(path))


def load_baseline(path: Path) -> BaselineFile:
    where = f"baseline file {path}"
    try:
        text = _read(path)
    except LoadError as exc:
        raise LoadError(f"baseline file: {exc}") from None
    file = _validate(BaselineFile, _parse(text, where), where)
    if not file.checksum:
        raise LoadError(f"{where}: it has no checksum; export it again")
    return file


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise LoadError(f"cannot read {path}: {type(exc).__name__}") from None


def _parse(text: str, where: str) -> Any:
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        keys = [key for key, _ in pairs]
        if len(keys) != len(set(keys)):
            raise LoadError(f"{where}: an object repeats a key")
        return dict(pairs)

    def constant(value: str) -> NoReturn:
        raise LoadError(f"{where}: {value} is not valid JSON")

    try:
        return json.loads(text, object_pairs_hook=unique, parse_constant=constant)
    except json.JSONDecodeError as exc:
        raise LoadError(f"{where}: invalid JSON ({exc.msg}, column {exc.colno})") from None


def _validate[Model: BaseModel](model: type[Model], data: Any, where: str) -> Model:
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        # Field locations and messages only: input values may be sensitive.
        problems = "; ".join(
            f"{'.'.join(map(str, error['loc'])) or 'record'}: {error['msg']}"
            for error in exc.errors()[:5]
        )
        raise LoadError(f"{where}: {problems}") from None
