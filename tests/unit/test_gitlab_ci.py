"""GitLab CI cannot run here, so the pipeline's safety properties are read from the file.

These checks parse .gitlab-ci.yml. They show what the pipeline is configured to do and that it
matches the repository (the install rules, the gate targets, the prompts); only a pipeline on
GitLab shows that it passes. GitLab's own linter is not run here.
"""

import re
from pathlib import Path
from typing import Any

import pytest

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parents[2]
TEXT = (ROOT / ".gitlab-ci.yml").read_text("utf-8")
CI: dict[str, Any] = yaml.safe_load(TEXT)
JOBS = {name: job for name, job in CI.items() if isinstance(job, dict) and "script" in job}
RESERVED = {"workflow", "default", "variables", "cache", "stages"}


def steps_before(name: str) -> list[str]:
    """The before_script of a job, taken from the template it extends when it has none."""
    job = CI[name]
    if "before_script" in job:
        return [str(line) for line in job["before_script"]]
    parents = job.get("extends", [])
    for parent in [parents] if isinstance(parents, str) else parents:
        return steps_before(parent)
    return []


def test_the_pipeline_defines_the_expected_jobs_and_stages() -> None:
    assert set(JOBS) == {"lint", "test", "self-test", "wheel", "gate"}
    assert CI["stages"] == ["check", "test", "package", "gate"]
    assert {job["stage"] for job in JOBS.values()} <= set(CI["stages"])
    assert set(CI) - set(JOBS) <= RESERVED | {".install"}


def test_the_default_image_is_python_3_13_with_git_and_bash() -> None:
    image = CI["default"]["image"]
    assert re.fullmatch(r"python:3\.13(\.\d+)?-bookworm", image), image  # not -slim: needs git


@pytest.mark.parametrize("name", sorted(JOBS))
def test_every_job_installs_with_the_constraints_and_checks_the_install(name: str) -> None:
    before = steps_before(name)
    installs = [i for i, line in enumerate(before) if "pip install" in line]
    checks = [i for i, line in enumerate(before) if "pip check" in line]
    assert installs and checks and max(checks) > max(installs), before
    requirements = [before[i] for i in installs if " -r " in before[i]]
    assert requirements and all("-c constraints.txt" in line for line in requirements), before
    assert "requirements-dev.txt" in requirements[0]


def test_nothing_in_the_pipeline_needs_a_secret_or_a_model() -> None:
    assert not re.search(
        r"secrets:|CI_JOB_TOKEN|CI_REGISTRY_PASSWORD|GROQ|API_KEY|\bdocker\b", TEXT
    )
    assert CI["variables"]["PROVIDER"] == "mock"
    assert CI["variables"]["STORE_RESPONSE_CONTENT"] == "false"
    assert "pull_policy" not in TEXT and "services:" not in TEXT  # no Docker-in-Docker yet


def test_duplicate_branch_and_merge_request_pipelines_are_avoided() -> None:
    rules = CI["workflow"]["rules"]
    never = [r for r in rules if r.get("when") == "never"]
    assert len(never) == 1 and "CI_OPEN_MERGE_REQUESTS" in never[0]["if"]
    assert any("merge_request_event" in r["if"] for r in rules)


def test_the_slow_wheel_job_never_starts_by_itself_on_a_merge_request() -> None:
    job = JOBS["wheel"]
    assert job["variables"] == {"SENTINELQA_VERIFY_WHEEL": "1"}
    assert "tests/integration/test_installed_wheel.py" in " ".join(job["script"])
    assert " -rP" in " ".join(job["script"])
    assert job["timeout"] == "25m"
    for rule in job["rules"]:
        if "merge_request_event" in rule["if"]:
            assert rule["when"] == "manual" and rule["allow_failure"] is True
    assert any("CI_DEFAULT_BRANCH" in r["if"] for r in job["rules"])


def test_the_test_job_runs_migrations_and_publishes_results() -> None:
    job = JOBS["test"]
    script = "\n".join(job["script"])
    assert (
        "sentinelqa db upgrade" in script and "alembic check" in script and "pytest --cov" in script
    )
    assert job["artifacts"]["when"] == "always"
    assert job["artifacts"]["reports"]["junit"] == "junit.xml"
    assert re.search(r"junitxml=junit\.xml", script) and "xml:coverage.xml" in script
    assert re.search(job["coverage"].strip("/"), "TOTAL     4000     70   1200     90    98%")


def test_lint_runs_ruff_the_format_check_and_mypy() -> None:
    assert JOBS["lint"]["script"] == ["ruff check .", "ruff format --check .", "mypy"]


def test_the_gate_runs_only_on_merge_requests_for_the_same_prompts_as_before() -> None:
    job = JOBS["gate"]
    assert [r["if"] for r in job["rules"]] == ['$CI_PIPELINE_SOURCE == "merge_request_event"']
    assert job["variables"] == {"GIT_DEPTH": "0"}
    matrix = job["parallel"]["matrix"]
    github = yaml.safe_load((ROOT / ".github" / "workflows" / "evaluation.yml").read_text("utf-8"))
    expected = {
        i["target"]: i["prompt"] for i in github["jobs"]["gate"]["strategy"]["matrix"]["include"]
    }
    assert {m["TARGET"]: m["PROMPT"] for m in matrix} == expected
    for prompt in expected.values():
        assert (ROOT / prompt).is_file()


def test_the_gate_keeps_its_reports_and_fails_with_the_gates_own_exit_code() -> None:
    job = JOBS["gate"]
    script = job["script"]
    assert script[0] == "code=0" and script[-1] == 'exit "$code"'
    gate = [line for line in script if "scripts/prompt_gate.sh" in line]
    assert len(gate) == 1 and gate[0].rstrip().endswith("|| code=$?")
    assert '"$CI_MERGE_REQUEST_DIFF_BASE_SHA"' in gate[0] and '"$PROMPT"' in gate[0]
    summary = [line for line in script if "scripts/gate_summary.py" in line]
    assert len(summary) == 1 and '--exit-code "$code"' in summary[0]
    assert script.index(gate[0]) < script.index(summary[0]) < len(script) - 1
    assert job["artifacts"]["when"] == "always"
    assert all(
        p.endswith((".json", ".html")) for p in job["artifacts"]["paths"]
    )  # never the database


def test_the_self_test_runs_the_offline_demo() -> None:
    assert JOBS["self-test"]["script"] == ["python -m sentinelqa demo"]
