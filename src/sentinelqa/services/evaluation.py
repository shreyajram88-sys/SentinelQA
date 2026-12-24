"""The single entry point for running and comparing evaluations."""

from contextlib import closing

from pydantic import ValidationError

from sentinelqa.core.exceptions import ConflictError, NotFoundError
from sentinelqa.core.git import current_commit
from sentinelqa.domain.baseline_file import BaselineFile
from sentinelqa.domain.datasets import DatasetVersion
from sentinelqa.domain.evaluation import (
    Baseline,
    Comparison,
    EvaluationSuite,
    RegressionPolicy,
    RunMetrics,
)
from sentinelqa.domain.generation import GenerationRequest, Message
from sentinelqa.domain.prompts import PromptVersion
from sentinelqa.domain.runs import RunConfig, RunRecord, RunStatus
from sentinelqa.engine.evaluator import build_evaluators
from sentinelqa.engine.regression_detector import compare
from sentinelqa.engine.runner import DEFAULT_MAX_TOKENS, execute
from sentinelqa.engine.scoring import compute_metrics
from sentinelqa.providers.base import LLMProvider
from sentinelqa.services.catalog import CatalogService
from sentinelqa.services.ports import ComparisonRepository
from sentinelqa.services.runs import RunService, without_content

_PARAMETERS = {"temperature", "max_tokens"}


class EvaluationService:
    def __init__(
        self, catalog: CatalogService, runs: RunService, comparisons: ComparisonRepository
    ) -> None:
        self._catalog = catalog
        self._runs = runs
        self._comparisons = comparisons

    def run(
        self,
        dataset: DatasetVersion,
        prompt: PromptVersion,
        suite: EvaluationSuite,
        provider: LLMProvider,
        *,
        seed: int | None = None,
        workers: int = 1,
    ) -> RunRecord:
        """Execute every case, persist the results and return the completed run."""
        evaluators = build_evaluators(suite.evaluators)  # fail before creating a run
        unknown = set(prompt.parameters) - _PARAMETERS
        if unknown:
            raise ConflictError(f"unsupported prompt parameters: {sorted(unknown)}")
        try:
            request = GenerationRequest.model_validate(
                {
                    "messages": [Message(role="user", content="")],
                    "max_tokens": DEFAULT_MAX_TOKENS,
                    **prompt.parameters,
                    "seed": seed,
                }
            )
        except ValidationError:
            raise ConflictError("prompt parameters have invalid values") from None
        self._catalog.register_dataset(dataset)
        self._catalog.register_prompt(prompt)
        run = self._runs.create(
            RunConfig(
                dataset_name=dataset.name,
                dataset_hash=dataset.content_hash,
                dataset_version=dataset.version,
                prompt_name=prompt.name,
                prompt_hash=prompt.content_hash,
                prompt_version=prompt.version,
                suite_name=suite.name,
                provider=provider.name,
                model=provider.resolve_model(request),
                evaluators=tuple(e.ref for e in evaluators),
                parameters={"temperature": request.temperature, "max_tokens": request.max_tokens},
                seed=seed,
                policy=suite.policy.model_dump(mode="json"),
                git_commit=current_commit(),
            )
        )
        self._runs.transition(run.run_id, RunStatus.RUNNING)
        try:
            results = []
            stream = execute(dataset, prompt, provider, evaluators, request, workers=workers)
            with closing(stream):  # stop paying for cases as soon as one cannot be kept
                for result in stream:  # in completion order, so nothing waits to be saved
                    self._runs.record(run.run_id, result)
                    results.append(result)
            position = {case.case_id: index for index, case in enumerate(dataset.cases)}
            results.sort(key=lambda result: position[result.case_id])
            metrics = compute_metrics(results, [spec.id for spec in suite.evaluators])
            self._runs.set_metrics(run.run_id, metrics)
        except BaseException:
            self._runs.transition(run.run_id, RunStatus.FAILED)
            raise
        return self._runs.transition(run.run_id, RunStatus.COMPLETED)

    def set_baseline(self, name: str, run_id: str, *, replace: bool = False) -> Baseline:
        """Only a completed run whose errors are within its own policy can be a baseline."""
        run = self._runs.get(run_id)
        if run.status is not RunStatus.COMPLETED or run.metrics is None:
            raise ConflictError("only a completed run can become a baseline")
        metrics = RunMetrics.model_validate(run.metrics)
        if metrics.error_rate > self._policy(run).max_error_rate:
            raise ConflictError("a run with execution errors cannot become a baseline")
        baseline = Baseline(name=name, run_id=run_id)
        self._comparisons.set_baseline(baseline, replace=replace)
        return baseline

    def baseline(self, name: str) -> Baseline:
        return self._comparisons.get_baseline(name)

    def export_baseline(self, name: str) -> BaselineFile:
        run = self._runs.get(self._comparisons.get_baseline(name).run_id)
        return BaselineFile(
            name=name,
            dataset=self._dataset(run),
            prompt=self._catalog.prompt(run.config.prompt_name, run.config.prompt_hash),
            run=run,
            results=tuple(without_content(result) for result in self._runs.results(run.run_id)),
        ).sealed()

    def import_baseline(self, file: BaselineFile, *, replace: bool = False) -> Baseline:
        """Store the file's run and point the baseline name at it."""
        try:
            current = self._comparisons.get_baseline(file.name)
        except NotFoundError:
            pass
        else:
            if current.run_id != file.run.run_id and not replace:
                raise ConflictError(f"baseline already exists: {file.name} (use --replace)")
        self._catalog.register_dataset(file.dataset)
        self._catalog.register_prompt(file.prompt)
        self._runs.add_completed(file.run, file.results)
        return self.set_baseline(file.name, file.run.run_id, replace=True)

    def compare(self, run_id: str, baseline_name: str) -> Comparison:
        """Compare under the candidate run's recorded policy and persist the outcome."""
        return self._compare(run_id, self._comparisons.get_baseline(baseline_name))

    def compare_replay(self, run_id: str, original_id: str) -> Comparison:
        """Compare a replay with the run it repeats. No baseline is created or changed."""
        return self._compare(
            run_id, Baseline(name=f"original run {original_id}", run_id=original_id)
        )

    def _compare(self, run_id: str, reference: Baseline) -> Comparison:
        baseline, candidate = self._runs.get(reference.run_id), self._runs.get(run_id)
        comparison = compare(
            reference,
            baseline,
            candidate,
            self._runs.results(baseline.run_id),
            self._runs.results(candidate.run_id),
            self._policy(candidate),
            baseline_dataset=self._dataset(baseline),
            candidate_dataset=self._dataset(candidate),
        )
        self._comparisons.add_comparison(comparison)
        return comparison

    def comparisons(self, run_id: str) -> list[Comparison]:
        return self._comparisons.comparisons(run_id)

    def _dataset(self, run: RunRecord) -> DatasetVersion:
        return self._catalog.dataset(run.config.dataset_name, run.config.dataset_hash)

    @staticmethod
    def _policy(run: RunRecord) -> RegressionPolicy:
        return RegressionPolicy.model_validate(run.config.model_dump(mode="json")["policy"])
