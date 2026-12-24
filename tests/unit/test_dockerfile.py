"""The Dockerfile cannot be built here (no Docker), so its safety properties are read from it.

These checks parse the file. They show that the instructions are consistent with the build context,
the packaging and the application; only a real `docker build` shows that the image builds and runs.
"""

import ast
import importlib.util
import re
import shlex
import sys
import tomllib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
BASE = (
    "python:3.13-slim-bookworm"
    "@sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7"
)

Instruction = tuple[str, str]


def instructions(text: str) -> list[Instruction]:
    """The Dockerfile's instructions with continuation lines joined and comments dropped."""
    found: list[Instruction] = []
    pending = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not pending and (not line or line.startswith("#")):
            continue
        if line.startswith("#"):
            continue
        pending += line[:-1] + " " if line.endswith("\\") else line
        if not line.endswith("\\"):
            keyword, _, rest = pending.partition(" ")
            found.append((keyword.upper(), rest.strip()))
            pending = ""
    return found


def stages(text: str) -> dict[str, list[Instruction]]:
    named: dict[str, list[Instruction]] = {}
    current: list[Instruction] = []
    for keyword, rest in instructions(text):
        if keyword == "FROM":
            current = named.setdefault(rest.split(" AS ")[-1].strip(), [])
        current.append((keyword, rest))
    return named


TEXT = (ROOT / "Dockerfile").read_text("utf-8")
STAGES = stages(TEXT)
EVERYTHING = instructions(TEXT)


def load_context_emulation() -> Any:
    spec = importlib.util.spec_from_file_location(
        "docker_context_emulation", ROOT / "tests" / "unit" / "test_docker_context.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def runs(stage: str) -> list[str]:
    return [rest for keyword, rest in STAGES[stage] if keyword == "RUN"]


def pip_commands(stage: str) -> list[str]:
    """Each `pip ...` command of the stage's RUN lines, split at `&&`."""
    found: list[str] = []
    for run in runs(stage):
        found += [part.strip() for part in run.split("&&") if re.search(r"\bpip\b", part)]
    return found


def test_there_are_two_stages_on_the_approved_base_image() -> None:
    assert list(STAGES) == ["builder", "runtime"]
    for name, steps in STAGES.items():
        assert steps[0] == ("FROM", f"{BASE} AS {name}")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
    assert project["requires-python"].startswith(">=3.13")


def test_every_file_the_build_reads_is_in_the_allow_listed_context() -> None:
    emulation = load_context_emulation()
    available = set(emulation.context_files(ROOT, emulation.RULES))
    sources: list[str] = []
    for keyword, rest in EVERYTHING:
        if keyword == "COPY" and "--from=" not in rest:
            words = [w for w in shlex.split(rest) if not w.startswith("--")]
            sources += words[:-1]
        if keyword == "RUN":
            sources += re.findall(r"--mount=type=bind,source=([^,\s]+)", rest)
    assert sources
    for source in sources:
        wanted = source.rstrip("/")
        assert any(f == wanted or f.startswith(wanted + "/") for f in available), source


def test_the_runtime_stage_copies_nothing_from_the_repository() -> None:
    assert not [rest for keyword, rest in STAGES["runtime"] if keyword in {"COPY", "ADD"}]
    text = "\n".join(rest for _, rest in EVERYTHING)
    for forbidden in ("alembic.ini", "tests", "datasets", "prompts", "suites", "requirements-dev"):
        assert forbidden not in text, forbidden
    assert "COPY src" in TEXT and "COPY src" not in "\n".join(
        f"{k} {r}" for k, r in STAGES["runtime"]
    )


def test_every_pip_command_uses_the_constraints() -> None:
    for stage in STAGES:
        commands = [c for c in pip_commands(stage) if re.search(r"\bpip (install|wheel)\b", c)]
        assert commands
        for command in commands:
            assert re.search(r"-c\s+\S*constraints\.txt\b", command), command


def test_the_build_backend_is_pinned_as_in_pyproject() -> None:
    build = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["build-system"]
    assert build["requires"] == ["setuptools==84.2.1"]
    installs = [c for c in pip_commands("builder") if "pip install" in c]
    assert any('"setuptools==84.2.1"' in c or " setuptools==84.2.1" in c for c in installs)
    app_build = [c for c in pip_commands("builder") if c.endswith(" .")]
    assert (
        len(app_build) == 1
        and "--no-deps" in app_build[0]
        and "--no-build-isolation" in app_build[0]
    )
    dependencies = [c for c in pip_commands("builder") if "-r requirements.txt" in c]
    assert len(dependencies) == 1 and "--only-binary=:all:" in dependencies[0]


def test_the_runtime_stage_installs_offline_from_the_builder_wheels_and_checks() -> None:
    installs = [c for c in pip_commands("runtime") if "pip install" in c]
    assert len(installs) == 1
    install = installs[0]
    assert "--no-index" in install and "--find-links=/wheels" in install
    assert re.search(r"\bsentinelqa$", install) and " -e " not in install
    assert not re.search(r"--(extra-)?index-url|pip download", " ".join(pip_commands("runtime")))
    run = next(r for r in runs("runtime") if "pip install" in r)
    assert run.index("pip install") < run.index("pip check")
    assert "--mount=type=bind,from=builder,source=/wheels,target=/wheels" in run
    assert not [rest for keyword, rest in EVERYTHING if keyword == "COPY" and "--from" in rest]


def test_the_container_runs_as_uid_10001_and_owns_its_data_directory() -> None:
    steps = STAGES["runtime"]
    users = [i for i, (keyword, _) in enumerate(steps) if keyword == "USER"]
    assert users
    assert {k for k, _ in steps[users[-1] + 1 :]} <= {"EXPOSE", "CMD"}  # nothing else runs as it
    assert steps[users[-1]][1].split(":")[0] in {"10001", "sentinelqa"}
    text = "\n".join(rest for _, rest in steps)
    assert re.search(r"useradd\b[^&]*--uid 10001\b", text)
    chown = next(i for i, (_, rest) in enumerate(steps) if "chown" in rest and "/app/data" in rest)
    assert chown < users[-1]
    assert "mkdir /app/data" in text


def test_the_default_command_serves_the_real_asgi_application() -> None:
    cmd = [rest for keyword, rest in STAGES["runtime"] if keyword == "CMD"]
    assert len(cmd) == 1
    words: list[str] = ast.literal_eval(cmd[0])  # exec form: no shell
    assert words[0] == "uvicorn"
    module, _, attribute = words[1].partition(":")
    assert (module, attribute) == ("sentinelqa.api.main", "app")
    spec = importlib.util.find_spec(module)
    assert spec is not None and spec.origin is not None
    tree = ast.parse(Path(spec.origin).read_text("utf-8"))
    assigned = [
        t.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        for t in node.targets
        if isinstance(t, ast.Name)
    ]
    assert attribute in assigned
    assert words[words.index("--host") + 1] == "0.0.0.0"  # noqa: S104
    port = words[words.index("--port") + 1]
    assert [rest for keyword, rest in STAGES["runtime"] if keyword == "EXPOSE"] == [port]
    assert '"/health"' in (Path(spec.origin).parent / "routes.py").read_text("utf-8")


def test_no_secret_health_check_or_startup_migration_is_baked_in() -> None:
    assert not [1 for keyword, _ in EVERYTHING if keyword == "HEALTHCHECK"]
    names = " ".join(
        " ".join(re.findall(r"([A-Za-z_]\w*)(?:=|$|\s)", rest))
        for keyword, rest in EVERYTHING
        if keyword in {"ENV", "ARG"}
    )
    assert not re.search(r"KEY|TOKEN|SECRET|PASSWORD|GROQ|DATABASE_URL", names, re.I)
    assert ".env" not in "\n".join(rest for _, rest in EVERYTHING)
    assert not [1 for keyword, _ in EVERYTHING if keyword == "ENTRYPOINT"]
    cmd = next(rest for keyword, rest in STAGES["runtime"] if keyword == "CMD")
    assert "db upgrade" not in cmd and "alembic" not in cmd and "sentinelqa" in cmd
