"""The Docker CI job and its smoke-test script cannot run here (no Docker), so they are read.

These checks cover the workflow wiring, the script's text and its control flow. The flow tests run
the script against a stand-in `docker` command that only records calls: they show that the script
stops at a failed check and removes exactly the resources it created. They say nothing about the
image: only the real job on GitHub builds and runs it.
"""

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "verify_docker.sh"
TEXT = (ROOT / ".github" / "workflows" / "tests.yml").read_text("utf-8")
WORKFLOW: dict[Any, Any] = yaml.safe_load(TEXT)
JOB: dict[str, Any] = WORKFLOW["jobs"]["docker"]
SCRIPT_TEXT = SCRIPT.read_text("utf-8")


def runs() -> list[str]:
    return [str(step.get("run", "")) for step in JOB["steps"]]


def test_the_docker_job_exists_beside_the_unchanged_jobs() -> None:
    assert {"test", "wheel", "docker"} <= set(WORKFLOW["jobs"])
    assert WORKFLOW["permissions"] == {"contents": "read"}
    assert "permissions" not in JOB  # nothing broader than the workflow's read-only token
    assert "secrets." not in TEXT and "GROQ" not in TEXT


def test_the_docker_job_runs_on_ubuntu_with_a_bounded_timeout_and_no_dependencies() -> None:
    assert JOB["runs-on"] == "ubuntu-latest"
    assert 0 < JOB.get("timeout-minutes", 0) <= 30
    assert "needs" not in JOB and "if" not in JOB and "strategy" not in JOB


def test_the_docker_job_builds_the_production_dockerfile_from_the_restricted_context() -> None:
    (build,) = [run for run in runs() if "docker build" in run]
    assert re.search(r"docker build\b[^\n]*\s\.$", build.strip()), "the context must be `.`"
    assert not re.search(r"(^|\s)(-f|--file|--target|--build-arg|--secret|--push)\b", build)
    assert "--tag" in build
    checkout = JOB["steps"][0]
    assert checkout["uses"].startswith("actions/checkout@")
    assert checkout["with"] == {"persist-credentials": False}
    assert not [run for run in runs() if re.search(r"docker (login|push|pull)", run)]


def test_the_docker_job_runs_the_smoke_test_against_the_image_it_built() -> None:
    (build,) = [run for run in runs() if "docker build" in run]
    (smoke,) = [run for run in runs() if "verify_docker.sh" in run]
    tag = re.search(r"--tag\s+(\S+)", build)
    assert tag and smoke.split() == ["bash", "scripts/verify_docker.sh", tag[1]]
    assert runs().index(build) < runs().index(smoke)
    assert SCRIPT.is_file()


def test_the_docker_job_installs_nothing_on_the_runner() -> None:
    assert not [run for run in runs() if re.search(r"\b(pip|python|apt|apt-get|npm)\b", run)]
    assert not [s for s in JOB["steps"] if "setup-python" in str(s.get("uses", ""))]


def bash_works() -> bool:
    bash = shutil.which("bash")
    if bash is None:
        return False
    done = subprocess.run([bash, "-c", "echo ok"], capture_output=True, text=True, check=False)
    return done.returncode == 0 and done.stdout.strip() == "ok"


needs_bash = pytest.mark.skipif(not bash_works(), reason="needs a working bash")


@needs_bash
def test_the_script_is_valid_bash() -> None:
    done = subprocess.run(
        ["bash", "-n", SCRIPT.as_posix()], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr


def test_the_script_is_strict_cleans_up_and_never_prunes() -> None:
    assert SCRIPT_TEXT.startswith("#!/usr/bin/env bash\n")
    assert "\nset -euo pipefail\n" in SCRIPT_TEXT
    assert "trap cleanup EXIT" in SCRIPT_TEXT
    assert "\r" not in SCRIPT_TEXT  # a CR would break bash on Linux
    code = "\n".join(line for line in SCRIPT_TEXT.splitlines() if not line.lstrip().startswith("#"))
    for broad in ("prune", "docker ps", "docker images", "rm -f $(", "volume ls", "kill"):
        assert broad not in code, broad
    removals = re.findall(r"docker (?:rm|volume rm)[^\n]*", SCRIPT_TEXT)
    assert removals and all('"$item"' in r for r in removals)  # only what it tracked
    assert 'PREFIX="sentinelqa-smoke-' in SCRIPT_TEXT


def test_the_script_keeps_the_default_command_and_a_free_host_port_and_no_credential() -> None:
    (start,) = [line for line in SCRIPT_TEXT.splitlines() if "docker run -d" in line]
    assert start.split(">")[0].strip().endswith('"$IMAGE"'), (
        "the API command must not be overridden"
    )
    assert "-p 127.0.0.1::8000" in start
    assert not re.search(r"-p\s+\S*\d+:\d+", SCRIPT_TEXT)  # no fixed host port anywhere
    assert not re.search(r"(KEY|TOKEN|SECRET|PASSWORD)=", SCRIPT_TEXT)
    assert "docker pull" not in SCRIPT_TEXT and "docker login" not in SCRIPT_TEXT


def test_the_script_expects_the_documented_exit_code_for_invalid_configuration() -> None:
    source = (ROOT / "src" / "sentinelqa" / "cli" / "commands.py").read_text("utf-8")
    assert 'self.exit(3, f"error: {message}\\n")' in source  # argument and usage errors
    assert source.count("return 3") >= 3
    assert SCRIPT_TEXT.count("-eq 3 ] || fail") == 2


def test_the_health_check_in_the_script_is_the_one_in_compose() -> None:
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text("utf-8"))
    code = compose["services"]["sentinelqa"]["healthcheck"]["test"][3]
    assert re.search(r'^HEALTH_CODE="(.*)"$', SCRIPT_TEXT, re.M)[1] == code  # type: ignore[index]


@needs_bash
def test_the_expected_migration_revision_is_read_from_the_checkout() -> None:
    line = re.search(r'^HEAD_REVISION="\$\((.*)\)"$', SCRIPT_TEXT, re.M)
    assert line
    done = subprocess.run(
        ["bash", "-c", f'ROOT="{ROOT.as_posix()}"; {line[1]}'],
        capture_output=True,
        text=True,
        check=False,
    )
    versions = ROOT / "src" / "sentinelqa" / "storage" / "migrations" / "versions"
    revisions = [
        m[1]
        for path in sorted(versions.glob("*.py"))
        if (m := re.search(r'^revision\s*=\s*"([^"]+)"', path.read_text("utf-8"), re.M))
    ]
    assert done.stdout.strip() == revisions[-1] != ""


STAND_IN = """#!/usr/bin/env bash
echo "$*" >> "$SHIM_LOG"
case "$1" in
  image)
    [ "${SHIM_NO_IMAGE:-}" = 1 ] && exit 1
    case "$*" in *Config.User*) echo "10001:10001" ;; esac
    exit 0 ;;
  volume) [ "$2" = create ] && echo "$3"; exit 0 ;;
  run)
    case "$*" in
      *geteuid*) echo "10001 10001"; exit 0 ;;
      *-v*) echo "simulated failure"; exit 1 ;;
    esac
    exit 0 ;;
esac
exit 0
"""


def run_script(tmp_path: Path, *arguments: str, **environment: str) -> tuple[int, str, list[str]]:
    shim = tmp_path / "bin"
    shim.mkdir()
    (shim / "docker").write_text(STAND_IN, "utf-8", newline="\n")
    (shim / "docker").chmod(0o755)  # Linux skips a file on PATH that is not executable
    log = tmp_path / "calls.log"
    log.write_text("", "utf-8")
    env = {**os.environ, "SHIM_LOG": log.as_posix(), **environment}
    env["PATH"] = os.pathsep.join([str(shim), os.environ["PATH"]])
    done = subprocess.run(
        ["bash", SCRIPT.as_posix(), *arguments],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )
    return done.returncode, done.stdout + done.stderr, log.read_text("utf-8").splitlines()


@needs_bash
def test_flow_without_an_image_name_the_script_prints_usage_and_does_nothing(
    tmp_path: Path,
) -> None:
    code, output, calls = run_script(tmp_path)
    assert code == 2 and "usage:" in output and calls == []


@needs_bash
def test_flow_a_missing_image_stops_before_creating_anything(tmp_path: Path) -> None:
    code, output, calls = run_script(tmp_path, "img:ci", SHIM_NO_IMAGE="1")
    assert code == 1 and "does not exist" in output
    assert not [c for c in calls if c.startswith(("run", "volume create"))]


@needs_bash
def test_flow_a_failed_check_stops_the_script_and_removes_only_its_own_resources(
    tmp_path: Path,
) -> None:
    code, output, calls = run_script(tmp_path, "img:ci")
    assert code == 1 and "FAIL  writing to /app/data" in output
    assert "PASS  runs as uid and gid 10001" in output  # earlier checks ran, later ones did not
    assert "PASS  /app/data is writable" not in output
    created = [c.split()[2] for c in calls if c.startswith("volume create")]
    assert len(created) == 1 and re.fullmatch(r"sentinelqa-smoke-\d+-\d+-vol-data", created[0])
    removed = [c.split()[2] for c in calls if c.startswith("volume rm")]
    assert removed == created
    forced = [c.split()[2] for c in calls if c.startswith("rm -f")]
    assert forced and all(name.startswith("sentinelqa-smoke-") for name in forced)
    assert not [c for c in calls if re.search(r"prune|\bps\b|images|volume ls", c)]


class FakeMetadata:
    """Stands in for importlib.metadata with a few invented distributions."""

    class PackageNotFoundError(Exception):
        pass

    def __init__(self, requires: dict[str, list[str]]) -> None:
        self.table = requires

    def distributions(self) -> list[Any]:
        return [type("Distribution", (), {"metadata": {"Name": n}})() for n in self.table]

    def distribution(self, name: str) -> Any:
        if name not in self.table:
            raise self.PackageNotFoundError(name)
        return type("Distribution", (), {"requires": self.table[name]})()


def reachable_from(requires: dict[str, list[str]]) -> set[str]:
    """Runs the image scan's dependency walk (the code in verify_docker.sh) on invented metadata."""
    start = SCRIPT_TEXT.index("def norm(name):")
    end = SCRIPT_TEXT.index("extra = sorted(")
    scope: dict[str, Any] = {"re": re, "md": FakeMetadata(requires)}
    exec(SCRIPT_TEXT[start:end], scope)  # noqa: S102 - our own script, with invented metadata
    return set(scope["reachable"])


def test_the_image_scan_follows_requested_extras_and_ignores_unrequested_ones() -> None:
    requires = {
        "sentinelqa": ["web[standard]>=1", "plain", "Typing_Extensions>=4"],
        "web": ["fast>=1; extra == 'standard'", "testtool; extra == 'test'"],
        "plain": ['testtool; extra == "test"', "leaf; python_version >= '3.13'"],
        "typing-extensions": [],
        "fast": [],
        "leaf": [],
        "testtool": ["deep"],
        "deep": [],
    }
    found = reachable_from(requires)
    assert found == {"sentinelqa", "web", "fast", "plain", "leaf", "typing-extensions"}
    assert "testtool" not in found and "deep" not in found  # a dev tool must not look required


def test_the_image_scan_applies_an_extra_that_is_requested_after_the_package_is_first_seen() -> (
    None
):
    requires = {
        "sentinelqa": ["lib", "app[more]"],
        "lib": [],
        "app": ["lib2; extra == 'more'", "lib"],
        "lib2": [],
    }
    assert reachable_from(requires) == {"sentinelqa", "lib", "app", "lib2"}
