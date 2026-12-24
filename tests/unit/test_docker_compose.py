"""Compose cannot run here (no Docker), so its safety properties are read from the file.

The checks parse docker-compose.yml and compare it with the Dockerfile and the application. They do
not show that `docker compose up` works. The health-check command is the exception: its Python code
is run for real against the application served on a local port.
"""

import ast
import importlib.util
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from sentinelqa.core.config import Settings

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parents[2]
COMPOSE: dict[str, Any] = yaml.safe_load((ROOT / "docker-compose.yml").read_text("utf-8"))
SERVICE: dict[str, Any] = COMPOSE["services"]["sentinelqa"]
SUBSTITUTION = re.compile(r"^\$\{(?P<name>[A-Z_]+):-(?P<default>[^}]*)\}$")


def load_dockerfile_checks() -> Any:
    spec = importlib.util.spec_from_file_location(
        "dockerfile_checks", ROOT / "tests" / "unit" / "test_dockerfile.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


RUNTIME: list[tuple[str, str]] = load_dockerfile_checks().STAGES["runtime"]
EXPOSED = [rest for keyword, rest in RUNTIME if keyword == "EXPOSE"][0]


def health_code() -> str:
    """The Python source that the health check runs."""
    test = SERVICE["healthcheck"]["test"]
    assert test[:3] == ["CMD", "python", "-c"] and len(test) == 4
    return str(test[3])


def test_there_is_one_service_built_from_the_runtime_stage_of_the_dockerfile() -> None:
    assert set(COMPOSE) == {"services", "volumes"}
    assert list(COMPOSE["services"]) == ["sentinelqa"]
    assert SERVICE["build"] == {"context": ".", "target": "runtime"}
    assert "AS runtime" in [rest for keyword, rest in RUNTIME if keyword == "FROM"][0]


def test_the_service_keeps_the_images_api_command_and_user_and_adds_no_privileges() -> None:
    for key in ("command", "entrypoint", "user", "privileged", "cap_add", "network_mode", "pid"):
        assert key not in SERVICE, key
    assert SERVICE.get("cap_drop") == ["ALL"]
    assert SERVICE["security_opt"] == ["no-new-privileges:true"]
    cmd = [rest for keyword, rest in RUNTIME if keyword == "CMD"][0]
    assert "sentinelqa.api.main:app" in cmd and "db upgrade" not in cmd  # no startup migration


def test_data_lives_on_the_named_volume_at_app_data() -> None:
    assert SERVICE["volumes"] == ["sentinelqa-data:/app/data"]
    assert "sentinelqa-data" in COMPOSE["volumes"]
    assert [rest for keyword, rest in RUNTIME if keyword == "WORKDIR"][-1] == "/app"
    data_owner = [rest for keyword, rest in RUNTIME if "chown" in rest and "/app/data" in rest]
    assert data_owner  # the image owns /app/data for uid 10001, which a new named volume copies


def test_the_default_database_is_inside_the_volume() -> None:
    match = SUBSTITUTION.match(SERVICE["environment"]["DATABASE_URL"])
    assert match and match["name"] == "DATABASE_URL"
    assert match["default"] == "sqlite:////app/data/sentinelqa.db"  # four slashes: absolute


def test_only_real_settings_are_passed_and_no_secret_is_written_in() -> None:
    fields = {name.upper() for name in Settings.model_fields}
    environment: dict[str, str] = SERVICE["environment"]
    assert set(environment) <= fields
    for name, value in environment.items():
        match = SUBSTITUTION.match(value)
        assert match and match["name"] == name, f"{name} must come from the caller's environment"
    assert SUBSTITUTION.match(environment["GROQ_API_KEY"])["default"] == ""  # type: ignore[index]
    assert "PROVIDER" not in environment  # so the offline mock stays the default


def test_one_port_is_published_on_loopback_and_matches_the_dockerfile() -> None:
    assert SERVICE["ports"] == [f"127.0.0.1:{EXPOSED}:{EXPOSED}"]
    cmd = [rest for keyword, rest in RUNTIME if keyword == "CMD"][0]
    assert ast.literal_eval(cmd)[ast.literal_eval(cmd).index("--port") + 1] == EXPOSED


def test_the_health_check_calls_the_real_endpoint_with_the_standard_library() -> None:
    code = health_code()
    tree = ast.parse(code)  # a syntax error would only show when the container runs
    imports = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert imports == {"urllib.request"}
    strings = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)]
    assert f"http://127.0.0.1:{EXPOSED}/health" in strings  # the whole URL, not a longer path
    assert '"/health"' in (ROOT / "src/sentinelqa/api/routes.py").read_text("utf-8")
    check = SERVICE["healthcheck"]
    assert "curl" not in str(check) and "wget" not in str(check)
    seconds = {k: int(str(check[k]).rstrip("s")) for k in ("interval", "timeout", "start_period")}
    assert seconds["timeout"] < seconds["interval"] and seconds["start_period"] > 0
    assert int(re.search(r"timeout=(\d+)", code)[1]) < seconds["timeout"]  # type: ignore[index]
    assert check["retries"] >= 2
    assert not [1 for keyword, _ in RUNTIME if keyword == "HEALTHCHECK"]  # Compose owns it


def child_environment() -> dict[str, str]:
    """The environment without the coverage variables that `pytest --cov` sets for child processes.

    With them the children record statement data, not the branch data of the main process, and the
    final combine step can fail. Nothing these children run needs measuring.
    """
    return {k: v for k, v in os.environ.items() if not k.startswith(("COV_CORE_", "COVERAGE_"))}


def run_health_check(port: int) -> int:
    code = health_code().replace(f":{EXPOSED}/", f":{port}/")
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, timeout=30, env=child_environment()
    )
    return done.returncode


def test_the_health_check_code_passes_against_the_served_app_and_fails_without_it() -> None:
    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    assert run_health_check(port) != 0  # nothing is listening yet
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "sentinelqa.api.main:app", "--host", "127.0.0.1"]
        + ["--port", str(port), "--log-level", "warning"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=child_environment(),
    )
    try:
        deadline = time.monotonic() + 30
        while run_health_check(port) != 0:
            assert time.monotonic() < deadline, "the application did not become healthy"
            assert server.poll() is None, "the application server exited"
            time.sleep(0.3)
    finally:
        server.terminate()
        try:
            server.wait(10)
        except subprocess.TimeoutExpired:
            server.kill()
    assert run_health_check(port) != 0  # and it fails again once the server is gone
