"""Scripted mock responses. These simulate a model; they are not one.

`keyword_classifier` follows the category guide written in the prompt, so editing the prompt
changes its answers deterministically. It only demonstrates the evaluation workflow and says
nothing about how a real model would respond to the same edit.
"""

import re

from sentinelqa.core.exceptions import ProviderConfigurationError
from sentinelqa.domain.generation import GenerationRequest
from sentinelqa.providers.mock_provider import MockProvider

_GUIDE = re.compile(r"^- ([a-z_]+):(.*)$", re.MULTILINE)
_MARKER = "Customer message:"


def keyword_classifier(request: GenerationRequest) -> str:
    """Answer with the listed category whose keywords occur most often in the message."""
    text = "\n".join(message.content for message in request.messages)
    instructions, _, message = text.rpartition(_MARKER)
    best, best_hits = "other", 0
    for category, keywords in _GUIDE.findall(instructions):
        hits = sum(
            bool(re.search(rf"\b{re.escape(word.strip())}\b", message, re.IGNORECASE))
            for word in keywords.split(",")
            if word.strip()
        )
        if hits > best_hits:
            best, best_hits = category, hits
    return best


def build_mock(behaviour: str | None) -> MockProvider:
    if behaviour is None:
        return MockProvider()
    if behaviour == "keyword_classifier":
        return MockProvider(responder=keyword_classifier, model="mock-keyword-classifier-1")
    raise ProviderConfigurationError(f"unknown mock behaviour: {behaviour}")
