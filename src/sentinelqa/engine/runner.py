"""Execute every case of a dataset. No case is ever dropped."""

from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor

from sentinelqa.core.exceptions import EvaluatorError, PromptRenderError
from sentinelqa.domain.datasets import DatasetVersion, TestCase
from sentinelqa.domain.generation import (
    GenerationRequest,
    GenerationResult,
    ProviderErrorInfo,
    ProviderErrorKind,
)
from sentinelqa.domain.prompts import PromptVersion
from sentinelqa.domain.runs import CaseResult, Score
from sentinelqa.engine.evaluator import Evaluator
from sentinelqa.providers.base import LLMProvider

DEFAULT_MAX_TOKENS = 256


def execute(
    dataset: DatasetVersion,
    prompt: PromptVersion,
    provider: LLMProvider,
    evaluators: Sequence[Evaluator],
    parameters: GenerationRequest,
    *,
    workers: int = 1,
) -> Iterator[CaseResult]:
    """Yield results in dataset order. `parameters` supplies model settings, not messages."""

    def one(case: TestCase) -> CaseResult:
        return _run_case(case, prompt, provider, evaluators, parameters)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        yield from pool.map(one, dataset.cases)


def _run_case(
    case: TestCase,
    prompt: PromptVersion,
    provider: LLMProvider,
    evaluators: Sequence[Evaluator],
    parameters: GenerationRequest,
) -> CaseResult:
    try:
        text = prompt.render(case.inputs)
    except PromptRenderError as exc:
        return _errored(case, provider, parameters, "prompt_render", str(exc))
    messages = GenerationRequest.from_text(text, system=prompt.system).messages
    try:
        generation = provider.generate(parameters.model_copy(update={"messages": messages}))
    except Exception as exc:
        # The exception text may quote the prompt, so only its type is kept.
        message = f"provider raised {type(exc).__name__}"
        return _errored(case, provider, parameters, "provider:unknown", message)
    if generation.error:
        return CaseResult(
            case_id=case.case_id,
            category=case.category,
            generation=generation,
            error_category=f"provider:{generation.error.kind.value}",
        )
    scores = tuple(_score(evaluator, generation.text, case) for evaluator in evaluators)
    return CaseResult(
        case_id=case.case_id,
        category=case.category,
        generation=generation,
        scores=scores,
        error_category="evaluator" if any(score.error for score in scores) else None,
    )


def _score(evaluator: Evaluator, output: str, case: TestCase) -> Score:
    try:
        return evaluator.evaluate(output, case)
    except Exception as exc:
        message = str(exc) if isinstance(exc, EvaluatorError) else type(exc).__name__
        return Score(evaluator=evaluator.ref, value=0.0, reason=message, error=message)


def _errored(
    case: TestCase,
    provider: LLMProvider,
    parameters: GenerationRequest,
    category: str,
    message: str,
) -> CaseResult:
    error = ProviderErrorInfo(kind=ProviderErrorKind.INVALID_REQUEST, message=message)
    return CaseResult(
        case_id=case.case_id,
        category=case.category,
        error_category=category,
        generation=GenerationResult(
            provider=provider.name,
            requested_model=provider.resolve_model(parameters),
            attempts=0,
            error=error,
        ),
    )
