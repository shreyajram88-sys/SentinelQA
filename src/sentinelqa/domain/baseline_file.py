"""A baseline as one self-contained document, so it can be kept in Git and used in CI."""

from typing import Literal, Self

from pydantic import Field, model_validator

from sentinelqa.domain.base import FrozenModel, content_hash
from sentinelqa.domain.datasets import DatasetVersion
from sentinelqa.domain.prompts import PromptVersion
from sentinelqa.domain.runs import CaseResult, RunRecord, RunStatus


class BaselineFile(FrozenModel):
    """The checksum catches accidental edits. It does not prove who made the file."""

    format: Literal[1] = 1
    name: str = Field(min_length=1, max_length=200)
    dataset: DatasetVersion
    prompt: PromptVersion
    run: RunRecord
    results: tuple[CaseResult, ...]
    checksum: str = ""

    def compute_checksum(self) -> str:
        return content_hash(self.model_dump(mode="json", exclude={"checksum"}))

    def sealed(self) -> Self:
        return self.model_copy(update={"checksum": self.compute_checksum()})

    @model_validator(mode="after")
    def is_consistent(self) -> Self:
        config = self.run.config
        if self.run.status is not RunStatus.COMPLETED or self.run.metrics is None:
            raise ValueError("the run is not complete")
        if (self.dataset.name, self.dataset.content_hash) != (
            config.dataset_name,
            config.dataset_hash,
        ):
            raise ValueError("the dataset is not the one the run used")
        if (self.prompt.name, self.prompt.content_hash) != (config.prompt_name, config.prompt_hash):
            raise ValueError("the prompt is not the one the run used")
        if sorted(r.case_id for r in self.results) != sorted(c.case_id for c in self.dataset.cases):
            raise ValueError("the results do not cover the dataset exactly")
        if self.checksum and self.checksum != self.compute_checksum():
            raise ValueError("the content does not match its checksum; export it again")
        return self
