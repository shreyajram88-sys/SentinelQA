"""Build the wheel, install it into a clean virtual environment and use it from there.

The checks prove that the installed distribution works without the source checkout: the wheel is
built from a staged copy of the sources, installed (not editable) with the pinned constraints,
and then every check runs with `python -I` from an empty scratch directory. Standard library
only. Everything it creates lives in a scratch directory that is removed at the end.

Usage: python scripts/verify_wheel.py [--wheel FILE] [--keep]

The demonstration reads its fixtures (datasets, prompts, suites) from the checkout through
`--root`, because they are not part of the wheel.
"""

import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import venv
from collections.abc import Callable, Sequence
from contextlib import closing
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
VERSIONS = Path("src") / "sentinelqa" / "storage" / "migrations" / "versions"
CORE_TABLES = {
    "alembic_version",
    "baselines",
    "case_results",
    "comparisons",
    "dataset_versions",
    "evaluation_runs",
    "prompt_versions",
}
# Settings that must not leak from the caller's environment into the checks.
SETTING_PREFIXES = (
    "APP_ENV", "DATABASE_", "LOG_", "API_TIMEOUT", "MAX_", "EVALUATION_", "COST_", "PROVIDER",
    "REQUESTS_PER", "RETRY_", "CACHE_", "GROQ_", "STORE_RESPONSE", "PYTHON", "VIRTUAL_ENV", "PIP_",
)  # fmt: skip

# Runs inside the installed environment and prints what the installed package looks like.
PROBE = """
import importlib, importlib.metadata as md, importlib.util, json, sys, sysconfig
dist = md.distribution("sentinelqa")
names = [
    "sentinelqa", "sentinelqa.cli.commands", "sentinelqa.workflows", "sentinelqa.api.main",
    "sentinelqa.reporting.html_report", "sentinelqa.reporting.json_report",
    "sentinelqa.storage.database", "sentinelqa.engine.runner",
]
files = {name: str(importlib.import_module(name).__file__) for name in names}
main = importlib.util.find_spec("sentinelqa.__main__")  # importing it would run the CLI
files["sentinelqa.__main__"] = str(main.origin) if main else ""
import sentinelqa
from sentinelqa.api.main import app
print(json.dumps({
    "name": dist.metadata["Name"], "version": dist.version,
    "package_version": sentinelqa.__version__,
    "requires_python": dist.metadata["Requires-Python"], "requires": dist.requires or [],
    "location": str(dist.locate_file("")), "purelib": sysconfig.get_paths()["purelib"],
    "direct_url": dist.read_text("direct_url.json"), "files": files,
    "paths": sorted(app.openapi()["paths"]), "sys_path": sys.path,
}))
"""


class Failure(Exception):
    """A check did not hold."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise Failure(message)


def clean_environment(extra: dict[str, str] | None = None) -> dict[str, str]:
    """The caller's environment without settings, keys or Python overrides."""
    kept = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith(SETTING_PREFIXES)
    }
    kept.update({"PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1"})
    kept.update(extra or {})
    return kept


def run(
    command: Sequence[str | Path],
    cwd: Path,
    env: dict[str, str],
    timeout: int = 900,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(part) for part in command],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def stage_sources(target: Path) -> None:
    """Copy only what the wheel is built from, so that stale build folders cannot leak in."""
    target.mkdir(parents=True)
    for name in ("pyproject.toml", "README.md", "LICENSE", "requirements.txt"):
        shutil.copy2(ROOT / name, target / name)
    shutil.copytree(
        ROOT / "src",
        target / "src",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info"),
    )


def build_wheel(scratch: Path) -> Path:
    stage, dist = scratch / "stage", scratch / "dist"
    stage_sources(stage)
    done = run(
        [sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-input", "-w", dist, stage],
        scratch,
        clean_environment(),
    )
    require(done.returncode == 0, f"building the wheel failed:\n{done.stdout}\n{done.stderr}")
    wheels = sorted(dist.glob("*.whl"))
    require(len(wheels) == 1, f"expected exactly one wheel, found {[w.name for w in wheels]}")
    return wheels[0]


def environment_python(environment: Path) -> Path:
    folder, name = ("Scripts", "python.exe") if os.name == "nt" else ("bin", "python")
    return environment / folder / name


def require_ok(done: subprocess.CompletedProcess[str], what: str) -> str:
    require(done.returncode == 0, f"{what} exited {done.returncode}:\n{done.stdout}{done.stderr}")
    return done.stdout


def inside(path: str, folder: str) -> bool:
    return Path(path).resolve().is_relative_to(Path(folder).resolve())


def probe(python: Path, run_dir: Path, env: dict[str, str]) -> dict[str, Any]:
    output = require_ok(run([python, "-I", "-c", PROBE], run_dir, env), "the import probe")
    found: dict[str, Any] = json.loads(output)
    return found


def check_metadata(info: dict[str, Any], wheel: Path) -> str:
    require(info["name"].lower() == "sentinelqa", f"unexpected name {info['name']}")
    require(wheel.name.split("-")[1] == info["version"], "version differs from the wheel name")
    require(info["version"] == info["package_version"], "metadata and __version__ differ")
    require(info["requires_python"] == "<3.14,>=3.13", f"Requires-Python {info['requires_python']}")
    declared = {
        re.match(r"[A-Za-z0-9_.\-]+", line).group(0).lower()  # type: ignore[union-attr]
        for line in (ROOT / "requirements.txt").read_text("utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    }
    installed = {re.match(r"[A-Za-z0-9_.\-]+", r).group(0).lower() for r in info["requires"]}  # type: ignore[union-attr]
    require(installed == declared, f"dependency metadata differs: {installed ^ declared}")
    require("scikit-learn" not in installed, "scikit-learn is declared")
    require(any(r.replace(" ", "") == "sqlalchemy==2.0.49" for r in info["requires"]), "pin lost")
    direct = json.loads(info["direct_url"]) if info["direct_url"] else {}
    require(not direct.get("dir_info", {}).get("editable", False), "installed as editable")
    return f"sentinelqa {info['version']}, {len(installed)} dependencies, Requires-Python ok"


def check_isolation(info: dict[str, Any]) -> str:
    for name, path in info["files"].items():
        require(inside(path, info["purelib"]), f"{name} is outside site-packages: {path}")
        require(not inside(path, str(ROOT)), f"{name} resolves into the checkout: {path}")
    stray = [entry for entry in info["sys_path"] if entry and inside(entry, str(ROOT))]
    require(not stray, f"the checkout is on sys.path: {stray}")
    require("/health" in info["paths"], f"/health is not documented: {info['paths']}")
    return f"{len(info['files'])} modules under site-packages, none under the checkout"


def check_cli(python: Path, run_dir: Path, env: dict[str, str]) -> str:
    text = require_ok(run([python, "-I", "-m", "sentinelqa", "--help"], run_dir, env), "--help")
    commands = {"db", "run", "compare", "demo"}
    require(all(word in text for word in commands), f"commands missing from --help:\n{text}")
    sub = require_ok(run([python, "-I", "-m", "sentinelqa", "run", "--help"], run_dir, env), "run")
    require("--dataset" in sub and "--baseline" in sub, "run --help is incomplete")
    return "db, run, compare and demo are available"


def expected_head() -> str:
    revisions = [
        match.group(1)
        for path in sorted((ROOT / VERSIONS).glob("*.py"))
        if (match := re.search(r'^revision\s*=\s*"([^"]+)"', path.read_text("utf-8"), re.M))
    ]
    require(bool(revisions), "no migration revision found in the checkout")
    return revisions[-1]


def database_state(path: Path) -> tuple[str, set[str], str]:
    with closing(sqlite3.connect(path)) as connection:
        rows = connection.execute("select version_num from alembic_version").fetchall()
        tables = {
            row[0]
            for row in connection.execute("select name from sqlite_master where type='table'")
        }
        integrity = str(connection.execute("pragma integrity_check").fetchone()[0])
    require(len(rows) == 1, f"alembic_version has {len(rows)} rows")
    return str(rows[0][0]), tables, integrity


def check_migrations(python: Path, run_dir: Path, env: dict[str, str]) -> str:
    database = run_dir / "migrated.db"
    local = {**env, "DATABASE_URL": f"sqlite:///{database.as_posix()}"}
    command = [python, "-I", "-m", "sentinelqa", "db", "upgrade"]
    for attempt in ("first", "second"):
        text = require_ok(run(command, run_dir, local), f"db upgrade ({attempt} run)")
        require("up to date" in text, f"unexpected output: {text}")
    head, tables, integrity = database_state(database)
    require(head == expected_head(), f"revision {head}, expected {expected_head()}")
    require(CORE_TABLES <= tables, f"tables missing: {CORE_TABLES - tables}")
    require(integrity == "ok", f"integrity check: {integrity}")
    require(not (run_dir / "alembic.ini").exists(), "an alembic.ini was needed")
    return f"revision {head}, {len(tables)} tables, repeatable, no alembic.ini needed"


def check_evaluation(python: Path, run_dir: Path, env: dict[str, str]) -> str:
    reports = run_dir / "demo-reports"
    command = [python, "-I", "-m", "sentinelqa", "demo", "--root", ROOT, "--report-dir", reports]
    text = require_ok(run(command, run_dir, env), "demo")
    require("Demo succeeded" in text, f"unexpected demo output:\n{text}")
    documents = [json.loads(path.read_text("utf-8")) for path in sorted(reports.glob("*.json"))]
    require(len(documents) == 2, f"expected two reports, found {len(documents)}")
    documents.sort(key=lambda d: d["run"]["created_at"])
    verdicts = [d["comparison"]["verdict"] for d in documents]
    require(verdicts == ["pass", "regression"], f"verdicts {verdicts}")
    require(all(d["schema_version"] == 1 for d in documents), "unexpected schema_version")
    require(all(d["run"]["config"]["provider"] == "mock" for d in documents), "not the mock")
    require(len(list(reports.glob("*.html"))) == 2, "an HTML report is missing")
    require((run_dir / "data" / "demo.db").is_file(), "the demo database is not in the run dir")
    return "demo ran offline: PASS then REGRESSION, JSON and HTML reports written"


def check_failures(python: Path, run_dir: Path, env: dict[str, str]) -> str:
    database = run_dir / "migrated.db"
    before = database_state(database)
    local = {**env, "DATABASE_URL": f"sqlite:///{database.as_posix()}"}
    fixtures = ROOT / "datasets" / "golden" / "customer_support.json"
    prompt = ROOT / "prompts" / "customer_classifier" / "baseline.json"
    suite = ROOT / "suites" / "customer_support.json"
    blocker = run_dir / "not-a-folder"
    blocker.write_text("a file where a folder is needed", "utf-8")
    cases: list[tuple[str, list[str | Path], dict[str, str], str]] = [
        (
            "a missing dataset",
            ["run", "--dataset", run_dir / "none.json", "--prompt", prompt, "--suite", suite],
            local,
            "cannot read",
        ),
        (
            "an unusable database path",
            ["db", "upgrade"],
            {**env, "DATABASE_URL": f"sqlite:///{(blocker / 'x.db').as_posix()}"},
            "error:",
        ),
        ("an invalid setting", ["db", "upgrade"], {**local, "LOG_LEVEL": "loud"}, "invalid config"),
        (
            "Groq without a key",
            ["run", "--provider", "groq", "--dataset", fixtures, "--prompt", prompt,
             "--suite", suite],
            local,
            "GROQ_API_KEY",
        ),
    ]  # fmt: skip
    for label, arguments, case_env, wanted in cases:
        done = run([python, "-I", "-m", "sentinelqa", *arguments], run_dir, case_env)
        require(done.returncode == 3, f"{label}: exit {done.returncode}, expected 3")
        require(wanted in done.stderr, f"{label}: no clear message in {done.stderr!r}")
        require("Traceback" not in done.stderr, f"{label}: a traceback was printed")
    require(database_state(database) == before, "a failing command changed the database")
    return f"{len(cases)} failures end with exit 3 and a clear message; the database is intact"


def run_checks(wheel: Path, scratch: Path, report: Callable[[str, bool, str], None]) -> bool:
    environment, run_dir = scratch / "venv", scratch / "run"
    run_dir.mkdir()
    venv.EnvBuilder(with_pip=True, clear=True).create(environment)
    python = environment_python(environment)
    env = clean_environment()
    install = run(
        [python, "-m", "pip", "install", "--no-input", "--disable-pip-version-check",
         "-c", ROOT / "constraints.txt", wheel],
        scratch,
        env,
    )  # fmt: skip
    require_ok(install, "installing the wheel")
    require_ok(run([python, "-m", "pip", "check"], scratch, env), "pip check")
    report("clean install", True, f"{wheel.name} installed with constraints.txt; pip check clean")
    info = probe(python, run_dir, env)
    steps: list[tuple[str, Callable[[], str]]] = [
        ("installed metadata", lambda: check_metadata(info, wheel)),
        ("import isolation", lambda: check_isolation(info)),
        ("command line", lambda: check_cli(python, run_dir, env)),
        ("database migrations", lambda: check_migrations(python, run_dir, env)),
        ("offline evaluation", lambda: check_evaluation(python, run_dir, env)),
        ("failure handling", lambda: check_failures(python, run_dir, env)),
    ]
    passed = True
    for name, step in steps:
        try:
            report(name, True, step())
        except Failure as failure:
            report(name, False, str(failure))
            passed = False
    return passed


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--wheel", type=Path, help="verify this wheel instead of building one")
    parser.add_argument("--keep", action="store_true", help="keep the scratch directory")
    arguments = parser.parse_args(argv)

    results: list[bool] = []

    def report(name: str, ok: bool, detail: str) -> None:
        results.append(ok)
        print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}", flush=True)

    scratch = Path(tempfile.mkdtemp(prefix="sentinelqa-wheel-")).resolve()
    try:
        require(not scratch.is_relative_to(ROOT), "the scratch directory is inside the checkout")
        wheel = arguments.wheel.resolve() if arguments.wheel else build_wheel(scratch)
        report("wheel", True, wheel.name)
        run_checks(wheel, scratch, report)
    except Failure as failure:
        report("setup", False, str(failure))
    finally:
        if arguments.keep:
            print(f"kept: {scratch}")
        else:
            shutil.rmtree(scratch, ignore_errors=True)
    ok = bool(results) and all(results)
    print("INSTALLED WHEEL VERIFIED" if ok else "INSTALLED WHEEL CHECK FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
