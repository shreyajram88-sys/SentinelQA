"""The constraints file must agree with the declared requirements, the Python range and CI."""

import re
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


def test_removed_dependencies_are_not_required_or_pinned() -> None:
    texts = [(ROOT / name).read_text("utf-8") for name in ("requirements.txt", "constraints.txt")]
    assert not any(name in text for text in texts for name in ("scikit-learn", "scipy"))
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


# The Docker job installs no Python packages on the runner: its Dockerfile installs them, with the
# constraints (tests/unit/test_dockerfile.py checks that). It alone is exempt from the three rules
# below, and only while it stays free of Python: a `setup-python` or `pip` step in it makes every
# rule apply to it again.
DOCKER_JOB = ("tests.yml", "docker")


def uses_python(steps: list[dict[str, Any]]) -> bool:
    return any(
        "setup-python" in str(step.get("uses", "")) or re.search(r"\b(pip|python)\b", run_of(step))
        for step in steps
    )


def is_exempt(file: str, job: str, steps: list[dict[str, Any]]) -> bool:
    return (file, job) == DOCKER_JOB and not uses_python(steps)


def python_jobs() -> list[tuple[str, str, list[dict[str, Any]]]]:
    return [j for j in workflow_jobs() if not is_exempt(*j)]


def version_problems(steps: list[dict[str, Any]]) -> list[str]:
    versions = [
        step["with"]["python-version"]
        for step in steps
        if str(step.get("uses", "")).startswith("actions/setup-python")
    ]
    return [] if versions == ["3.13"] else [f"python versions {versions}"]


def install_problems(steps: list[dict[str, Any]]) -> list[str]:
    installs = [run_of(step) for step in steps if "pip install -r" in run_of(step)]
    if not installs:
        return ["installs no requirements"]
    return [f"no constraints: {run}" for run in installs if "-c constraints.txt" not in run]


def pip_check_problems(steps: list[dict[str, Any]]) -> list[str]:
    # The order is that of the steps in the file. Step conditions are not evaluated.
    installs = [i for i, step in enumerate(steps) if "pip install" in run_of(step)]
    checks = [i for i, step in enumerate(steps) if "pip check" in run_of(step)]
    if not (installs and checks):
        return ["has no pip install or no pip check"]
    problems = []
    if max(checks) < max(installs):
        problems.append("pip check runs before the last install")
    if any(steps[i].get("continue-on-error") is True for i in checks):
        problems.append("pip check may fail silently")
    return problems


def test_every_workflow_job_uses_python_3_13() -> None:
    for file, job, steps in python_jobs():
        assert not version_problems(steps), (file, job)


def test_every_workflow_install_uses_the_constraints() -> None:
    for file, job, steps in python_jobs():
        assert not install_problems(steps), (file, job)


def test_pip_check_follows_the_last_install_of_every_job() -> None:
    for file, job, steps in python_jobs():
        assert not pip_check_problems(steps), (file, job)


def test_only_the_docker_job_is_exempt_and_every_other_job_stays_under_the_rules() -> None:
    exempt = [(f, j) for f, j, s in workflow_jobs() if is_exempt(f, j, s)]
    assert exempt == [DOCKER_JOB]
    ruled = {(f, j) for f, j, _ in python_jobs()}
    assert {("tests.yml", "test"), ("tests.yml", "wheel")} <= ruled
    assert {("evaluation.yml", "self-test"), ("evaluation.yml", "gate")} <= ruled


def test_the_exemption_ends_if_the_docker_job_gets_a_python_step() -> None:
    steps: list[dict[str, Any]] = [{"run": "docker build ."}]
    assert is_exempt(*DOCKER_JOB, steps)
    for extra in ({"run": "python -m pip install requests"}, {"uses": "actions/setup-python@v5"}):
        assert not is_exempt(*DOCKER_JOB, [*steps, extra])
    assert not is_exempt("tests.yml", "other", steps)  # the name is part of the exemption
    assert not is_exempt("evaluation.yml", "docker", steps)


def test_the_rules_still_reject_a_python_job_that_ignores_the_constraints() -> None:
    good: list[dict[str, Any]] = [
        {"uses": "actions/setup-python@v5", "with": {"python-version": "3.13"}},
        {"run": "python -m pip install -r requirements.txt -c constraints.txt"},
        {"run": "python -m pip check"},
    ]
    assert not (version_problems(good) + install_problems(good) + pip_check_problems(good))
    unconstrained = [good[0], {"run": "python -m pip install -r requirements.txt"}, good[2]]
    assert install_problems(unconstrained)
    assert install_problems([good[0], good[2]])  # no install of the requirements at all
    assert version_problems([{**good[0], "with": {"python-version": "3.12"}}, *good[1:]])
    assert version_problems(good[1:])  # no setup-python step
    assert pip_check_problems([good[0], good[2], good[1]])  # checked before the install
    assert pip_check_problems(good[:2])
    silent = [good[0], good[1], {**good[2], "continue-on-error": True}]
    assert pip_check_problems(silent)
