"""Immutable, content-addressed prompt versions."""

import json
import re
from collections.abc import Mapping

from pydantic import Field, field_validator

from sentinelqa.core.exceptions import PromptRenderError
from sentinelqa.domain.base import FrozenModel, JsonObject, content_hash

# Plain name substitution only: no attribute access or expressions from templates.
_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


class PromptVersion(FrozenModel):
    """A named prompt template; its identity is its content."""

    name: str = Field(min_length=1, max_length=200)
    template: str = Field(min_length=1)
    system: str | None = None
    parameters: JsonObject = Field(default_factory=dict, validate_default=True)
    # Descriptive only: not part of the content hash.
    version: str | None = None
    description: str | None = None

    @field_validator("system")
    @classmethod
    def system_is_literal(cls, value: str | None) -> str | None:
        if value and _PLACEHOLDER.search(value):
            raise ValueError("placeholders are not substituted in the system prompt")
        return value

    @property
    def variables(self) -> frozenset[str]:
        return frozenset(_PLACEHOLDER.findall(self.template))

    @property
    def content_hash(self) -> str:
        return content_hash(
            self.model_dump(mode="json", exclude={"name", "version", "description"})
        )

    def render(self, inputs: Mapping[str, object]) -> str:
        """Substitute `{{name}}` placeholders; non-strings are written as JSON."""
        missing = self.variables - inputs.keys()
        if missing:
            raise PromptRenderError(f"missing prompt variables: {', '.join(sorted(missing))}")

        def text(match: re.Match[str]) -> str:
            value = inputs[match.group(1)]
            return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)

        return _PLACEHOLDER.sub(text, self.template)
