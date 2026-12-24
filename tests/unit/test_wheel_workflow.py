"""The wheel job of tests.yml cannot be run here, so its essential properties are read from it."""

from pathlib import Path
from typing import Any

import pytest

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parents[2]
TEXT = (ROOT / ".github" / "workflows" / "tests.yml").read_text("utf-8")
WORKFLOW: dict[Any, Any] = yaml.safe_load(TEXT)
# YAML 1.1 reads `on` as True.
TRIGGERS: dict[str, Any] = WORKFLOW["on"] if "on" in WORKFLOW else WORKFLOW[True]


def wheel_steps() -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = WORKFLOW["jobs"]["wheel"]["steps"]
    return found


def test_the_wheel_job_runs_beside_the_test_job() -> None:
    assert set(WORKFLOW["jobs"]) == {"test", "wheel", "docker"}
    assert "needs" not in WORKFLOW["jobs"]["wheel"]  # runs in parallel with the test job


def test_the_wheel_job_runs_on_every_push_and_pull_request() -> None:
    assert set(TRIGGERS) == {"push", "pull_request"}
    assert not any(TRIGGERS.values())  # no branch or path filters
    assert "if" not in WORKFLOW["jobs"]["wheel"]


def test_the_wheel_job_runs_the_installed_wheel_test_with_the_gate_set() -> None:
    (verify,) = [s for s in wheel_steps() if "test_installed_wheel.py" in s.get("run", "")]
    assert verify["env"] == {"SENTINELQA_VERIFY_WHEEL": "1"}
    assert "pytest" in verify["run"] and "-rP" in verify["run"].split()


def test_the_wheel_job_has_an_explicit_timeout() -> None:
    assert WORKFLOW["jobs"]["wheel"]["timeout-minutes"] == 25


def test_the_workflow_is_keyless_and_read_only() -> None:
    assert "secrets." not in TEXT and "GROQ" not in TEXT
    assert WORKFLOW["permissions"] == {"contents": "read"}
    assert "permissions" not in WORKFLOW["jobs"]["wheel"]  # nothing broader than the workflow's
