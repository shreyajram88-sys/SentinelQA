"""Register and retrieve immutable dataset and prompt versions."""

from sentinelqa.domain.datasets import DatasetVersion
from sentinelqa.domain.prompts import PromptVersion
from sentinelqa.services.ports import CatalogRepository


class CatalogService:
    def __init__(self, catalog: CatalogRepository) -> None:
        self._catalog = catalog

    def register_dataset(self, dataset: DatasetVersion) -> str:
        """Store the version and return its content hash."""
        self._catalog.add_dataset(dataset)
        return dataset.content_hash

    def register_prompt(self, prompt: PromptVersion) -> str:
        self._catalog.add_prompt(prompt)
        return prompt.content_hash

    def dataset(self, name: str, content_hash: str | None = None) -> DatasetVersion:
        return self._catalog.get_dataset(name, content_hash)

    def prompt(self, name: str, content_hash: str | None = None) -> PromptVersion:
        return self._catalog.get_prompt(name, content_hash)
