"""Apply personal data redaction to datasets and prompts before they are used or stored."""

from collections import Counter

from sentinelqa.core.pii import count_pii, redact_value
from sentinelqa.domain.datasets import DatasetVersion
from sentinelqa.domain.prompts import PromptVersion

# Names, case ids, categories and versions identify results in reports, so they are not changed.
_CASE = ("inputs", "expected", "tags", "metadata")
_DATASET = ("description", "metadata")
_PROMPT = ("template", "system", "description")


def redact_dataset(dataset: DatasetVersion) -> DatasetVersion:
    document = dataset.model_dump(mode="json")
    for part, fields in [(document, _DATASET), *((case, _CASE) for case in document["cases"])]:
        part.update({field: redact_value(part[field]) for field in fields})
    return DatasetVersion.model_validate(document)


def redact_prompt(prompt: PromptVersion) -> PromptVersion:
    document = prompt.model_dump(mode="json")
    document.update({field: redact_value(document[field]) for field in _PROMPT})
    return PromptVersion.model_validate(document)


def personal_data(dataset: DatasetVersion, prompt: PromptVersion) -> Counter[str]:
    data, template = dataset.model_dump(mode="json"), prompt.model_dump(mode="json")
    return count_pii(
        [
            *(data[field] for field in _DATASET),
            *(case[field] for case in data["cases"] for field in _CASE),
            *(template[field] for field in _PROMPT),
        ]
    )
