"""Immutable, content-addressed golden dataset versions."""

from pydantic import Field, field_validator

from sentinelqa.domain.base import FrozenModel, JsonObject, content_hash


class TestCase(FrozenModel):
    """One golden example."""

    __test__ = False  # not a pytest class

    case_id: str = Field(min_length=1, max_length=200)
    inputs: JsonObject
    expected: str | None = None
    category: str = Field(default="general", min_length=1, max_length=100)
    tags: tuple[str, ...] = ()
    metadata: JsonObject = Field(default_factory=dict, validate_default=True)


class DatasetVersion(FrozenModel):
    """A named snapshot of test cases; its identity is its content."""

    name: str = Field(min_length=1, max_length=200)
    cases: tuple[TestCase, ...] = Field(min_length=1)
    # Descriptive only: not part of the content hash.
    version: str | None = None
    description: str | None = None
    metadata: JsonObject = Field(default_factory=dict, validate_default=True)

    @field_validator("cases")
    @classmethod
    def unique_case_ids(cls, cases: tuple[TestCase, ...]) -> tuple[TestCase, ...]:
        ids = [case.case_id for case in cases]
        if len(ids) != len(set(ids)):
            raise ValueError("case_id values must be unique within a dataset")
        return cases

    @property
    def content_hash(self) -> str:
        """Hash of the cases, independent of their order."""
        ordered = sorted(self.cases, key=lambda case: case.case_id)
        return content_hash([case.model_dump(mode="json") for case in ordered])
