"""The evaluation workflow cannot be run here, so its safety properties are read from the file."""

from pathlib import Path
from typing import Any

import pytest

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parents[2]
TEXT = (ROOT / ".github" / "workflows" / "evaluation.yml").read_text("utf-8")
WORKFLOW: dict[Any, Any] = yaml.safe_load(TEXT)


def steps(job: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = WORKFLOW["jobs"][job]["steps"]
    return found


def commands(job: str) -> str:
    return "\n".join(step.get("run", "") for step in steps(job))


def step(job: str, needle: str) -> dict[str, Any]:
    (found,) = [s for s in steps(job) if needle in s.get("run", "") + s.get("uses", "")]
    return found


def test_it_is_keyless_and_read_only() -> None:
    assert "secrets." not in TEXT and "GROQ" not in TEXT
    assert WORKFLOW["permissions"] == {"contents": "read"}
    assert WORKFLOW["env"] == {"PROVIDER": "mock", "STORE_RESPONSE_CONTENT": "false"}
    assert set(WORKFLOW["jobs"]) == {"self-test", "gate"}


def test_nothing_that_reads_the_gated_prompt_runs_before_the_gate() -> None:
    assert "pytest" not in commands("gate") and "demo" not in commands("gate")
    assert "needs" not in WORKFLOW["jobs"]["gate"]
    assert "sentinelqa demo" in commands("self-test")


def test_path_filters_cover_every_input() -> None:
    trigger = WORKFLOW["on"] if "on" in WORKFLOW else WORKFLOW[True]  # YAML 1.1: `on` is true
    assert set(trigger["pull_request"]["paths"]) == {
        "scripts/**",
        "src/**",
        "tests/**",
        "prompts/**",
        "suites/**",
        "datasets/golden/**",
        "requirements*.txt",
        "constraints.txt",
        "pyproject.toml",
        "alembic.ini",
        ".github/workflows/**",
    }


def test_both_prompts_are_gated_independently() -> None:
    strategy = WORKFLOW["jobs"]["gate"]["strategy"]
    assert strategy["fail-fast"] is False
    assert strategy["matrix"]["include"] == [
        {
            "target": "customer_classifier",
            "prompt": "prompts/customer_classifier/baseline.json",
        },
        {"target": "gate_proof", "prompt": "prompts/gate_proof/prompt.json"},
    ]
    assert all((ROOT / item["prompt"]).is_file() for item in strategy["matrix"]["include"])


def test_the_summary_and_the_reports_follow_a_failed_gate() -> None:
    gate = step("gate", "prompt_gate.sh")
    assert gate["id"] == "gate" and "exit $code" in gate["run"]
    for later in (step("gate", "gate_summary.py"), step("gate", "upload-artifact")):
        assert later["if"] == "${{ !cancelled() }}"
        assert steps("gate").index(later) > steps("gate").index(gate)
    assert "steps.gate.outputs.code" in step("gate", "gate_summary.py")["run"]


def test_a_rerun_replaces_the_artifact_of_its_own_target_only() -> None:
    upload = step("gate", "upload-artifact")["with"]
    assert upload["overwrite"] is True
    assert upload["name"] == "gate-reports-${{ matrix.target }}"  # one artifact per target


def test_checkout_keeps_no_token_and_still_fetches_what_the_gate_reads() -> None:
    for job in ("self-test", "gate"):
        (checkout,) = [s for s in steps(job) if s.get("uses", "").startswith("actions/checkout")]
        assert checkout["with"]["persist-credentials"] is False
    # The gate reads the base revision from the clone, so it needs the whole history.
    (gate_checkout,) = [
        s for s in steps("gate") if s.get("uses", "").startswith("actions/checkout")
    ]
    assert gate_checkout["with"]["fetch-depth"] == 0
    assert WORKFLOW["permissions"] == {"contents": "read"}


def test_only_report_files_are_uploaded() -> None:
    upload = step("gate", "upload-artifact")["with"]
    assert upload["path"].splitlines() == [
        "reports/gate/${{ matrix.target }}/**/*.json",
        "reports/gate/${{ matrix.target }}/**/*.html",
    ]
    assert upload["name"] == "gate-reports-${{ matrix.target }}"
    assert upload["if-no-files-found"] == "warn"
