"""Command line explanations and exit codes."""

import json
from pathlib import Path
from typing import Any

import pytest

from sentinelqa.cli.commands import main
from sentinelqa.cli.gate_output import render_comparison
from sentinelqa.core.config import get_settings

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = json.loads((ROOT / "datasets/golden/customer_support.json").read_text("utf-8"))
SUITE = json.loads((ROOT / "suites/customer_support.json").read_text("utf-8"))
BASELINE_PROMPT = ROOT / "prompts/customer_classifier/baseline.json"
DEGRADED_PROMPT = ROOT / "prompts/customer_classifier/degraded.json"


@pytest.fixture
def cli(tmp_path: Path) -> Any:
    """Two copies of every golden case, so measurement gates have enough distinct inputs."""
    cases = [
        case
        | {
            "case_id": f"{case['case_id']}-{copy}",
            "inputs": {"message": case["inputs"]["message"] + " " * copy + "."},
        }
        for case in GOLDEN["cases"]
        for copy in (0, 1)
    ]
    (tmp_path / "data.json").write_text(json.dumps(GOLDEN | {"cases": cases}), "utf-8")

    def run(policy: dict[str, object], *extra: str, prompt: Path = BASELINE_PROMPT) -> int:
        suite = SUITE | {"policy": SUITE["policy"] | policy}
        (tmp_path / "suite.json").write_text(json.dumps(suite), "utf-8")
        get_settings.cache_clear()
        return main(
            [
                "run",
                "--dataset", str(tmp_path / "data.json"),
                "--suite", str(tmp_path / "suite.json"),
                "--prompt", str(prompt),
                "--report-dir", str(tmp_path / "reports"),
                *extra,
            ]
        )  # fmt: skip

    return run


def test_pass_and_regression_are_explained(cli: Any, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli({}, "--set-baseline", "main") == 0
    capsys.readouterr()
    assert cli({}, "--baseline", "main") == 0
    output = capsys.readouterr().out
    for expected in (
        "VERDICT: PASS (exit 0)",
        "classification: no_meaningful_change",
        "pass rate and evaluators (paired cases):",
        "categories (regression beyond 5.0% if adjusted p <= 0.05; inconclusive beyond 5.0% "
        "if unadjusted p <= 0.05, or beyond 10.0% regardless):",
        "cases: paired 32, excluded 0 (baseline errored 0, missing 0; candidate errored 0",
        "policy: significance 0.05, pass-rate drop 5.0%, pass-rate unevaluated limit 5.0%",
    ):
        assert expected in output
    assert output.isascii()

    assert cli({}, "--baseline", "main", prompt=DEGRADED_PROMPT) == 1
    output = capsys.readouterr().out
    assert "VERDICT: REGRESSION (exit 1)" in output and "blocked by: confirmed regression" in output
    assert "REGRESSED" in output and "billing: 100.0% -> " in output


def test_token_gate_passes_and_latency_gate_cannot(
    cli: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    tokens = {"max_relative_increase": {"total_tokens": 0.1}}
    assert cli(tokens, "--set-baseline", "main") == 0
    assert cli(tokens, "--baseline", "main") == 0
    assert "[pass] total_tokens" in capsys.readouterr().out

    latency = {"max_relative_increase": {"latency_ms": 0.1}}
    assert cli(latency, "--baseline", "main") == 2  # the mock reports zero latency
    output = capsys.readouterr().out
    assert "blocked by: measurement gate without a clear result" in output
    assert "[inconclusive] latency_ms" in output

    cost = {"max_relative_increase": {"cost_usd": 0.1}}
    assert cli(cost, "--baseline", "main") == 2  # the mock reports zero cost
    assert "cost_usd: a zero baseline value leaves no ratio" in capsys.readouterr().out


def test_gates_not_reached_are_said_so(cli: Any, capsys: pytest.CaptureFixture[str]) -> None:
    policy = {"min_cases": 100, "max_relative_increase": {"total_tokens": 0.1}}
    assert cli({}, "--set-baseline", "main") == 0
    assert cli(policy, "--baseline", "main") == 2
    output = capsys.readouterr().out
    assert "blocked by: too few cases" in output
    assert "measurements: not evaluated" in output


def test_inconclusive_note_and_strict_level(cli: Any, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli({}, "--set-baseline", "main") == 0
    policy = {"significance_level": 0.001, "max_newly_failing_rate": 0.0}
    assert cli(policy, "--baseline", "main", prompt=DEGRADED_PROMPT) == 1
    output = capsys.readouterr().out
    assert "significance 0.001" in output
    assert "if adjusted p <= 0.001; inconclusive beyond 5.0% if unadjusted p <= 0.05" in output
    assert "category evidence" not in output
    assert "newly failing 0.0%" in output


@pytest.mark.parametrize(
    "policy",
    [
        {"max_pass_rate_drop": True},
        {"significance_level": "0.05"},
        {"significance_level": 0.5},
        {"max_relative_increase": {"speed": 1}},
    ],
)
def test_bad_policy_exits_3(
    cli: Any, capsys: pytest.CaptureFixture[str], policy: dict[str, object]
) -> None:
    assert cli(policy) == 3
    assert "error:" in capsys.readouterr().err


def test_a_comparison_without_analysis_still_renders() -> None:
    from sentinelqa.domain.evaluation import Comparison, RegressionPolicy
    from sentinelqa.domain.runs import Verdict

    old = Comparison(
        baseline_name="b",
        baseline_run_id="1",
        candidate_run_id="2",
        verdict=Verdict.INCONCLUSIVE,
        method="threshold",
        inconclusive_causes=("dataset_changed",),
        reasons=("the runs used different dataset content",),
        policy=RegressionPolicy(),
    )
    lines = render_comparison(old, 2)
    assert lines[0] == "  VERDICT: INCONCLUSIVE (exit 2)"
    assert "    blocked by: runs that cannot be compared" in lines
