"""The installed command and the example files that ship inside the package."""

import json
import tomllib
from importlib import import_module
from pathlib import Path

import pytest

from sentinelqa.workflows import EXAMPLES

ROOT = Path(__file__).resolve().parents[2]
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))


def test_the_sentinelqa_command_points_at_the_real_entry_point() -> None:
    module, _, name = PROJECT["project"]["scripts"]["sentinelqa"].partition(":")
    assert getattr(import_module(module), name) is import_module("sentinelqa.cli.commands").main


def test_the_example_files_are_declared_as_package_data() -> None:
    assert "examples/*.json" in PROJECT["tool"]["setuptools"]["package-data"]["sentinelqa"]


@pytest.mark.parametrize(
    ("packaged", "original"),
    [
        ("dataset.json", "datasets/golden/customer_support.json"),
        ("suite.json", "suites/customer_support.json"),
        ("prompt.json", "prompts/customer_classifier/baseline.json"),
        ("degraded_prompt.json", "prompts/customer_classifier/degraded.json"),
    ],
)
def test_the_packaged_examples_match_the_repository_fixtures(packaged: str, original: str) -> None:
    shipped = json.loads((EXAMPLES / packaged).read_text("utf-8"))
    assert shipped == json.loads((ROOT / original).read_text("utf-8"))


def test_the_action_never_puts_an_input_into_shell_code() -> None:
    yaml = pytest.importorskip("yaml")
    action = yaml.safe_load((ROOT / "action.yml").read_text("utf-8"))
    scripts = [step["run"] for step in action["runs"]["steps"] if "run" in step]
    assert len(scripts) == 2 and not any("${{" in script for script in scripts)
    assert action["inputs"]["provider"]["default"] == "mock"
    used = str([step.get("env") for step in action["runs"]["steps"]])
    assert all(f"inputs.{name} " in used for name in action["inputs"])


def test_ci_runs_the_action_from_this_checkout() -> None:
    yaml = pytest.importorskip("yaml")
    workflow = yaml.safe_load((ROOT / ".github/workflows/tests.yml").read_text("utf-8"))
    (step,) = [s for s in workflow["jobs"]["test"]["steps"] if s.get("uses") == "./"]
    assert step["with"]["base-ref"] == "HEAD" and "provider" not in step["with"]
    assert all((ROOT / step["with"][name]).is_file() for name in ("prompt", "dataset", "suite"))
