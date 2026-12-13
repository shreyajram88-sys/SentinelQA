"""Execute every case of a dataset. No case is ever dropped."""

from collections.abc import Generator, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from itertools import islice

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
) -> Generator[CaseResult]:
    """Yield each result as soon as it is ready, so a slow case holds nothing else back.

    The order is that of completion: a caller that needs dataset order sorts the results.
    `parameters` supplies model settings, not messages.

    Cases are submitted in dataset order, and at most `workers` of them are ever submitted and
    not yet kept by the caller. A replacement is submitted only when the caller asks for the next
    result, so a caller that stops (a failed write, an interrupt) pays for no further cases.
    Close the generator to stop: queued cases are cancelled, and cases already running are waited
    for and their results discarded.
    """

    def one(case: TestCase) -> CaseResult:
        return _run_case(case, prompt, provider, evaluators, parameters)

    waiting = enumerate(dataset.cases)
    pool = ThreadPoolExecutor(max_workers=workers)
    running: dict[Future[CaseResult], int] = {}  # each with its position in the dataset

    def submit(count: int) -> None:
        for position, case in islice(waiting, count):
            running[pool.submit(one, case)] = position

    def broken(future: Future[CaseResult]) -> bool:
        return future.done() and future.exception() is not None

    try:
        submit(workers)
        while running:
            finished = wait(running, return_when=FIRST_COMPLETED).done
            # Results that succeeded are handed over before a failure among them is raised.
            for future in sorted(finished, key=lambda f: (broken(f), running[f])):
                result = future.result()
                del running[future]
                yield result
                # Reached only when the caller asks for more, that is, after it kept this one.
                if not any(map(broken, running)):
                    submit(1)
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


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
