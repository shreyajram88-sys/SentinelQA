"""Build the wheel, install it into a clean virtual environment and use it from there.

The checks prove that the installed distribution works without the source checkout: the wheel is
built from a staged copy of the sources, installed (not editable) with the pinned constraints,
and then every check runs with `python -I` from an empty scratch directory. Standard library
only. Everything it creates lives in a scratch directory that is removed at the end.

Usage: python scripts/verify_wheel.py [--wheel FILE] [--installed-tests] [--keep]

With --installed-tests the repository's own test suite also runs against the installed wheel, from
a copy of the tests and fixtures that has no `src/` directory, so a test can only import the
installed package.

The demonstration and `init` use the example files inside the wheel, not the checkout.
"""

import argparse
import base64
import csv
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import venv
import zipfile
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
# Files the wheel must contain that no other check would miss: `py.typed` is only read by type
# checkers, and the migration template only when a migration is generated.
REQUIRED_MEMBERS = (
    "sentinelqa/py.typed",
    "sentinelqa/storage/migrations/script.py.mako",
    "sentinelqa/examples/dataset.json",
    "sentinelqa/examples/suite.json",
    "sentinelqa/examples/prompt.json",
    "sentinelqa/examples/degraded_prompt.json",
)
# Settings that must not leak from the caller's environment into the checks.
SETTING_PREFIXES = (
    "APP_ENV", "DATABASE_", "LOG_", "API_TIMEOUT", "MAX_", "EVALUATION_", "COST_", "PROVIDER",
    "REQUESTS_PER", "SENTINELQA_", "RETRY_", "CACHE_", "GROQ_", "OLLAMA_", "STORE_RESPONSE",
    "PYTHON", "VIRTUAL_ENV", "PIP_",
)  # fmt: skip

# Tests that read the repository itself (workflows, pyproject, sources) and so cannot run from a
# copy without it, plus the test that starts this script.
REPOSITORY_TESTS = (
    "tests/unit/test_dependency_constraints.py",
    "tests/unit/test_evaluation_workflow.py",
    "tests/unit/test_packaging_entry.py",
    "tests/unit/test_pinned_tools.py",
    "tests/unit/test_web_page.py",
    "tests/unit/test_version_consistency.py",
    "tests/unit/test_wheel_workflow.py",
    "tests/unit/test_docker_compose.py",
    "tests/unit/test_docker_context.py",
    "tests/unit/test_docker_workflow.py",
    "tests/unit/test_dockerfile.py",
    "tests/integration/test_installed_wheel.py",
)
# Fixtures and helpers the remaining tests read relative to the repository root.
TEST_FILES = ("tests", "baselines", "datasets", "prompts", "suites", "scripts")
ISOLATION_SUMMARY = "installed-distribution isolation:"

# Written next to the copied tests. It fails the whole session unless every sentinelqa module comes
# from the one site-packages folder that holds the installed wheel.
ISOLATION_CONFTEST = f"""
import sys
import sysconfig
from pathlib import Path

PURELIB = Path(sysconfig.get_paths()["purelib"]).resolve()


def pytest_sessionstart(session):
    import sentinelqa

    shadows = [
        entry for entry in sys.path
        if entry and (Path(entry) / "sentinelqa").exists() and Path(entry).resolve() != PURELIB
    ]
    assert not shadows, f"sentinelqa can be found outside site-packages: {{shadows}}"
    assert Path(sentinelqa.__file__).resolve().is_relative_to(PURELIB), sentinelqa.__file__


def pytest_sessionfinish(session):
    modules = {{
        name: module.__file__
        for name, module in list(sys.modules.items())
        if name.split(".")[0] == "sentinelqa" and getattr(module, "__file__", None)
    }}
    stray = [
        name for name, path in modules.items()
        if not Path(path).resolve().is_relative_to(PURELIB)
    ]
    assert modules and not stray, f"sentinelqa modules outside site-packages: {{stray}}"
    terminal = session.config.pluginmanager.get_plugin("terminalreporter")
    terminal.ensure_newline()
    terminal.write_line("{ISOLATION_SUMMARY} " + str(len(modules)) + " modules under site-packages")
"""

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


def check_wheel_contents(wheel: Path) -> str:
    """Read the wheel file itself: the required resources and the integrity of its RECORD."""
    require(zipfile.is_zipfile(wheel), f"{wheel.name} is not a zip archive")
    with zipfile.ZipFile(wheel) as archive:
        members = [name for name in archive.namelist() if not name.endswith("/")]
        require(len(members) == len(set(members)), "the wheel lists a file more than once")
        missing = [name for name in REQUIRED_MEMBERS if name not in members]
        require(not missing, f"the wheel does not contain {', '.join(missing)}")
        records = [n for n in members if n.endswith(".dist-info/RECORD") and n.count("/") == 1]
        require(len(records) == 1, f"expected one dist-info/RECORD, found {records}")
        record = records[0]
        rows = list(csv.reader(io.StringIO(archive.read(record).decode("utf-8"))))
        problems: list[str] = []
        listed: set[str] = set()
        for row in rows:
            if len(row) != 3:
                problems.append(f"RECORD has a malformed row: {row}")
                continue
            name, hash_field, size_field = row
            listed.add(name)
            if name == record:
                if hash_field or size_field:
                    problems.append(f"{record} must list itself with no hash or size")
                continue
            if name not in members:
                problems.append(f"{name} is listed in RECORD but not in the wheel")
                continue
            algorithm, _, value = hash_field.partition("=")
            if algorithm != "sha256":
                problems.append(f"{name}: RECORD must use a sha256 hash, found {hash_field!r}")
                continue
            data = archive.read(name)
            actual = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
            if value != actual:
                problems.append(
                    f"{name}: hash differs from RECORD (listed {value}, actual {actual})"
                )
            if size_field != str(len(data)):
                problems.append(
                    f"{name}: size differs from RECORD (listed {size_field}, actual {len(data)})"
                )
        if record not in listed:
            problems.append(f"{record} does not list itself")
        problems += [
            f"{name} is in the wheel but not listed in RECORD"
            for name in members
            if name not in listed
        ]
        require(not problems, "wheel RECORD check failed:\n  " + "\n  ".join(problems))
    return (
        f"{len(members)} files; py.typed and script.py.mako present; RECORD hashes and sizes match"
    )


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
    commands = {"db", "init", "run", "compare", "gate", "demo"}
    require(all(word in text for word in commands), f"commands missing from --help:\n{text}")
    sub = require_ok(run([python, "-I", "-m", "sentinelqa", "run", "--help"], run_dir, env), "run")
    require("--dataset" in sub and "--baseline" in sub, "run --help is incomplete")
    script = python.parent / ("sentinelqa.exe" if os.name == "nt" else "sentinelqa")
    installed = require_ok(run([script, "--help"], run_dir, env), "the sentinelqa command")
    require(installed == text, "the sentinelqa command and python -m sentinelqa differ")
    require_ok(run([script, "init", "starter"], run_dir, env), "init")
    require((run_dir / "starter" / "evals" / "prompt.json").is_file(), "init wrote no prompt")
    return "db, init, run, compare, gate and demo are available, also as `sentinelqa`"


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
    command: list[str | Path] = [python, "-I", "-m", "sentinelqa", "db", "upgrade"]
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
    command: list[str | Path] = [
        python,
        "-I",
        "-m",
        "sentinelqa",
        "demo",
        "--report-dir",
        reports,
    ]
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


def check_installed_tests(python: Path, scratch: Path, env: dict[str, str]) -> str:
    """Run the repository's tests against the installed wheel, from a copy without src/."""
    require_ok(
        run(
            [
                python,
                "-m",
                "pip",
                "install",
                "--no-input",
                "--disable-pip-version-check",
                "-c",
                ROOT / "constraints.txt",
                "pytest",
                "httpx",
            ],
            scratch,
            env,
        ),  # fmt: skip
        "installing the test tools",
    )
    copy = scratch / "installed-tests"
    copy.mkdir()
    for name in TEST_FILES:
        shutil.copytree(
            ROOT / name, copy / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc")
        )
    require(not (copy / "src").exists(), "the test copy contains src/")
    (copy / "conftest.py").write_text(ISOLATION_CONFTEST, "utf-8")
    command: list[str | Path] = [python, "-I", "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    command += ["-o", "addopts=", "--continue-on-collection-errors"]
    command += [f"--ignore={name}" for name in REPOSITORY_TESTS]
    done = run(command, copy, env, timeout=1800)
    tail = "\n".join(done.stdout.splitlines()[-40:])
    require(done.returncode == 0, f"the tests failed against the installed wheel:\n{tail}")
    require(ISOLATION_SUMMARY in done.stdout, "the isolation guard did not report")
    summary = [line for line in done.stdout.splitlines() if " passed" in line]
    isolation = [line for line in done.stdout.splitlines() if ISOLATION_SUMMARY in line]
    return f"{summary[-1].strip(' =')}; {isolation[-1]}"


def run_checks(
    wheel: Path,
    scratch: Path,
    report: Callable[[str, bool, str], None],
    installed_tests: bool = False,
) -> bool:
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
        ("wheel contents", lambda: check_wheel_contents(wheel)),
        ("installed metadata", lambda: check_metadata(info, wheel)),
        ("import isolation", lambda: check_isolation(info)),
        ("command line", lambda: check_cli(python, run_dir, env)),
        ("database migrations", lambda: check_migrations(python, run_dir, env)),
        ("offline evaluation", lambda: check_evaluation(python, run_dir, env)),
        ("failure handling", lambda: check_failures(python, run_dir, env)),
    ]
    if installed_tests:
        steps.append(("installed test suite", lambda: check_installed_tests(python, scratch, env)))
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
    parser.add_argument(
        "--installed-tests", action="store_true", help="also run the repository tests on the wheel"
    )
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
        run_checks(wheel, scratch, report, arguments.installed_tests)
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
