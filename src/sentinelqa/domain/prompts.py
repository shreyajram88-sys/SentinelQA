"""Immutable, content-addressed prompt versions."""

import re
from collections.abc import Mapping

from pydantic import Field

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

    @property
    def variables(self) -> frozenset[str]:
        return frozenset(_PLACEHOLDER.findall(self.template))

    @property
    def content_hash(self) -> str:
        return content_hash(self.model_dump(mode="json", exclude={"name"}))

    def render(self, inputs: Mapping[str, object]) -> str:
        """Substitute `{{name}}` placeholders; a missing variable is an error."""
        missing = self.variables - inputs.keys()
        if missing:
            raise PromptRenderError(f"missing prompt variables: {', '.join(sorted(missing))}")
        return _PLACEHOLDER.sub(lambda match: str(inputs[match.group(1)]), self.template)
