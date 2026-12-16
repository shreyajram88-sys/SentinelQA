"""The constraints file must agree with the declared requirements, the Python range and CI."""

import tomllib
from pathlib import Path
from typing import Any

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"


def lines(name: str) -> list[str]:
    """The non-empty lines of a requirements file, without comments."""
    text = (ROOT / name).read_text("utf-8")
    stripped = (line.split("#")[0].strip() for line in text.splitlines())
    return [line for line in stripped if line]


def pins() -> dict[str, Version]:
    found: dict[str, Version] = {}
    for line in lines("constraints.txt"):
        name, separator, version = line.partition("==")
        assert separator, f"a constraint must be an exact pin: {line}"
        found[canonicalize_name(name)] = Version(version)
    return found


@pytest.mark.parametrize("name", ["requirements.txt", "requirements-dev.txt"])
def test_every_requirement_is_pinned_inside_its_declared_range(name: str) -> None:
    pinned = pins()
    for line in lines(name):
        if line.startswith("-r"):
            continue
        requirement = Requirement(line)
        pin = pinned.get(canonicalize_name(requirement.name))
        assert pin is not None, f"{requirement.name} has no pin in constraints.txt"
        assert requirement.specifier.contains(pin, prereleases=True), requirement


def test_the_approved_sqlalchemy_pin_is_kept() -> None:
    assert pins()[canonicalize_name("sqlalchemy")] == Version("2.0.49")


def test_the_unused_scikit_learn_is_not_required_or_pinned() -> None:
    texts = [(ROOT / name).read_text("utf-8") for name in ("requirements.txt", "constraints.txt")]
    assert not any("scikit-learn" in text for text in texts)
    assert "sklearn" not in (ROOT / ".github" / "workflows" / "tests.yml").read_text("utf-8")


def test_only_python_3_13_is_supported() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
    assert project["requires-python"] == ">=3.13,<3.14"


def test_the_build_backend_is_pinned_exactly_and_needs_no_wheel_package() -> None:
    build = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["build-system"]
    requirements = [Requirement(line) for line in build["requires"]]
    assert [canonicalize_name(r.name) for r in requirements] == ["setuptools"]
    assert [str(r.specifier) for r in requirements][0].startswith("==")
    assert build["build-backend"] == "setuptools.build_meta"


def workflow_jobs() -> list[tuple[str, str, list[dict[str, Any]]]]:
    """Every job of every workflow as (file, job, steps). Skips the test if PyYAML is missing."""
    yaml = pytest.importorskip("yaml")
    found: list[tuple[str, str, list[dict[str, Any]]]] = []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        workflow = yaml.safe_load(path.read_text("utf-8"))
        for job_name, job in workflow["jobs"].items():
            found.append((path.name, job_name, job["steps"]))
    return found


def run_of(step: dict[str, Any]) -> str:
    return str(step.get("run", ""))


def test_every_workflow_job_uses_python_3_13() -> None:
    for file, job, steps in workflow_jobs():
        versions = [
            step["with"]["python-version"]
            for step in steps
            if str(step.get("uses", "")).startswith("actions/setup-python")
        ]
        assert versions == ["3.13"], (file, job, versions)


def test_every_workflow_install_uses_the_constraints() -> None:
    for file, job, steps in workflow_jobs():
        installs = [run_of(step) for step in steps if "pip install -r" in run_of(step)]
        assert installs, f"{file}: job {job} installs no requirements"
        assert all("-c constraints.txt" in run for run in installs), (file, job)


def test_pip_check_follows_the_last_install_of_every_job() -> None:
    # The order is that of the steps in the file. Step conditions are not evaluated.
    for file, job, steps in workflow_jobs():
        installs = [i for i, step in enumerate(steps) if "pip install" in run_of(step)]
        checks = [i for i, step in enumerate(steps) if "pip check" in run_of(step)]
        assert installs and checks, (file, job)
        assert max(checks) > max(installs), f"{file}: {job} checks before it has installed"
        assert all(steps[i].get("continue-on-error") is not True for i in checks), (file, job)
