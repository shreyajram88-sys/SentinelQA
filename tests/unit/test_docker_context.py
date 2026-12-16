"""The Docker build context is an allow-list, so a file reaches the image only if it is named.

Docker is not available here, so nothing below runs Docker. The matching of `.dockerignore` is
emulated from Docker's documented rules (patterns follow Go's filepath.Match plus `**` for any
number of directories, a leading `!` re-includes, the last matching line wins, and a pattern that
matches a directory covers what is inside it). The emulation is a local approximation: only a
`docker build` shows what Docker really sends. The last test builds the wheel from the simulated
context, which needs the package index, so it runs only when SENTINELQA_VERIFY_WHEEL=1.
"""

import importlib.util
import os
import re
import subprocess
import sys
import zipfile
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
IGNORE_FILE = ROOT / ".dockerignore"

# What the build needs, and the only things the allow-list may re-include.
BUILD_INPUTS = ("pyproject.toml", "README.md", "LICENSE", "requirements.txt", "constraints.txt")
ALLOWED = {*BUILD_INPUTS, "src"}


@dataclass(frozen=True)
class Rule:
    exception: bool  # a line that starts with `!`
    parts: tuple[str, ...]
    regex: re.Pattern[str]


def translate(pattern: str) -> str:
    """A pattern as a regular expression, as Docker does: `*` stays inside one directory."""
    out, i = "^", 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "*" and pattern[i + 1 : i + 2] == "*":
            i += 1
            if pattern[i + 1 : i + 2] == "/":
                i += 1
            out += ".*" if i + 1 == len(pattern) else "(.*/)?"
        elif ch == "*":
            out += "[^/]*"
        elif ch == "?":
            out += "[^/]"
        elif ch in ".$":
            out += "\\" + ch
        else:
            out += ch
        i += 1
    return out + "$"


def parse(text: str) -> list[Rule]:
    rules: list[Rule] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        exception = line.startswith("!")
        pattern = str(PurePosixPath(line[1:] if exception else line))
        rules.append(Rule(exception, tuple(pattern.split("/")), re.compile(translate(pattern))))
    return rules


def is_excluded(rules: list[Rule], path: str) -> bool:
    """Whether Docker leaves `path` (relative, with `/`) out of the context."""
    parents = path.split("/")[:-1]
    excluded = False
    for rule in rules:
        if rule.exception != excluded:
            continue  # nothing to re-include yet, or already excluded
        hit = rule.regex.match(path) is not None
        if not hit and parents and len(rule.parts) <= len(parents):
            hit = rule.regex.match("/".join(parents[: len(rule.parts)])) is not None
        if hit:
            excluded = not rule.exception
    return excluded


def may_hold_included(rules: list[Rule], parts: tuple[str, ...]) -> bool:
    """Whether a re-include rule could match inside the directory (so it must be searched)."""
    for rule in rules:
        if not rule.exception:
            continue
        if all(p == "**" or fnmatchcase(d, p) for d, p in zip(parts, rule.parts, strict=False)):
            return True
    return False


def context_files(root: Path, rules: list[Rule]) -> list[str]:
    """The files of `root` that the rules let into the build context."""
    found: list[str] = []
    for folder, names, files in os.walk(root):
        base = Path(folder).relative_to(root).as_posix()
        prefix = "" if base == "." else base + "/"
        names[:] = [
            n
            for n in names
            if not is_excluded(rules, prefix + n)
            or may_hold_included(rules, tuple((prefix + n).split("/")))
        ]
        found += [prefix + f for f in files if not is_excluded(rules, prefix + f)]
    return sorted(found)


RULES = parse(IGNORE_FILE.read_text("utf-8"))

REQUIRED_PATHS = [
    *BUILD_INPUTS,
    "src/sentinelqa/__init__.py",
    "src/sentinelqa/py.typed",
    "src/sentinelqa/storage/migrations/env.py",
    "src/sentinelqa/storage/migrations/script.py.mako",
    "src/sentinelqa/storage/migrations/versions/0001_initial_schema.py",
    "src/sentinelqa/deeply/nested/package/module.py",
]
EXCLUDED_PATHS = [
    ".env",
    ".env.local",
    ".env.example",
    ".git/config",
    ".github/workflows/tests.yml",
    ".venv/Lib/site-packages/pip/__init__.py",
    "tests/unit/test_domain.py",
    "tests/conftest.py",
    "datasets/golden/customer_support.json",
    "prompts/customer_classifier/baseline.json",
    "suites/customer_support.json",
    "data/sentinelqa.db",
    "sentinelqa.db",
    "reports/demo/run.json",
    "build/lib/sentinelqa/__init__.py",
    "dist/sentinelqa-0.1.0-py3-none-any.whl",
    ".pytest_cache/README.md",
    ".mypy_cache/3.13/x.json",
    ".coverage",
    ".vscode/settings.json",
    "docs/quickstart.md",
    "scripts/verify_wheel.py",
    "alembic.ini",
    "Dockerfile",
    "docker-compose.yml",
    "requirements-dev.txt",
    "traints.txt",
    "src/sentinelqa/__pycache__/__init__.cpython-313.pyc",
    "src/sentinelqa/a/b/c/__pycache__/m.cpython-313.pyc",
    "src/sentinelqa.egg-info/PKG-INFO",
    "src/sentinelqa/x/y/z.egg-info/SOURCES.txt",
    "src/sentinelqa/module.pyc",
    "src/sentinelqa/.env",
    "src/sentinelqa/deep/er/.env.production",
    "src/sentinelqa/local.db",
    "src/sentinelqa/deep/er/state.sqlite3",
    "src/sentinelqa/app.log",
]


@pytest.mark.parametrize("path", REQUIRED_PATHS)
def test_every_build_input_enters_the_context(path: str) -> None:
    assert not is_excluded(RULES, path), f"{path} is needed to build the wheel"


@pytest.mark.parametrize("path", EXCLUDED_PATHS)
def test_unrelated_sensitive_and_generated_files_stay_out(path: str) -> None:
    assert is_excluded(RULES, path), f"{path} must not be sent to the Docker daemon"


def test_the_ignore_file_denies_by_default_and_re_includes_only_the_build_inputs() -> None:
    assert RULES[0].regex.pattern == translate("*") and not RULES[0].exception
    re_included = {rule.parts[0] for rule in RULES if rule.exception}
    assert re_included == ALLOWED
    assert all(len(rule.parts) == 1 for rule in RULES if rule.exception)


def test_the_real_tree_yields_only_the_build_inputs_and_clean_source() -> None:
    files = context_files(ROOT, RULES)
    assert {f.split("/")[0] for f in files} == ALLOWED
    for name in BUILD_INPUTS:
        assert name in files
    expected = sorted(
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "src").rglob("*")
        if path.is_file()
        and "__pycache__" not in path.parts
        and not any(part.endswith(".egg-info") for part in path.parts)
        and path.suffix not in {".pyc", ".pyo", ".pyd", ".db", ".sqlite", ".sqlite3", ".log"}
        and not path.name.startswith(".env")
    )
    assert [f for f in files if f.startswith("src/")] == expected
    assert any(
        f.endswith("storage/migrations/versions/0002_metrics_baselines_comparisons.py")
        for f in files
    )


def test_the_real_context_has_no_secrets_tests_data_reports_or_caches() -> None:
    files = context_files(ROOT, RULES)
    banned = ("tests/", "datasets/", "prompts/", "suites/", "data/", "reports/", "scripts/")
    assert not [f for f in files if f.startswith(banned)]
    assert not [f for f in files if "__pycache__" in f or ".egg-info" in f or f.endswith(".pyc")]
    assert not [f for f in files if PurePosixPath(f).name.startswith(".env")]
    assert not [f for f in files if f.endswith((".db", ".sqlite", ".sqlite3", ".log"))]


def test_the_emulation_follows_the_documented_rules() -> None:
    rules = parse("*.md\nREADME-secret.md\n!README*.md\n")
    assert is_excluded(rules, "notes.md") and not is_excluded(rules, "README-secret.md")
    rules = parse("*\n!src\n**/*.tmp\n")
    assert not is_excluded(rules, "src/a/b/c.py")  # a re-included directory brings its files
    assert is_excluded(rules, "other/a.py") and is_excluded(rules, "src/a/b/c.tmp")
    rules = parse("**/cache\n")
    assert is_excluded(rules, "cache") and is_excluded(rules, "x/y/cache")  # `**` may be empty
    assert not is_excluded(rules, "x/cached")
    rules = parse("*\n!a\n!b\n*\n")
    assert is_excluded(rules, "a")  # the last matching line decides


def load_verify_wheel() -> Any:
    spec = importlib.util.spec_from_file_location(
        "verify_wheel_for_docker_context", ROOT / "scripts" / "verify_wheel.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.skipif(
    os.environ.get("SENTINELQA_VERIFY_WHEEL") != "1",
    reason="set SENTINELQA_VERIFY_WHEEL=1 to build a wheel from the simulated context",
)
def test_the_wheel_builds_from_the_simulated_build_context(tmp_path: Path) -> None:
    """A local approximation of the image's build step. It is not a Docker build."""
    verify = load_verify_wheel()
    context = tmp_path / "context"
    for relative in context_files(ROOT, RULES):
        target = context / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / relative).read_bytes())
    assert {p.name for p in context.iterdir()} == ALLOWED
    done = subprocess.run(
        [sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-input"]
        + ["-c", "constraints.txt", "-w", str(tmp_path / "dist"), "."],
        cwd=context,
        env=verify.clean_environment(),
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    (wheel,) = (tmp_path / "dist").glob("*.whl")
    verify.check_wheel_contents(wheel)  # py.typed, script.py.mako and the RECORD hashes
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
    assert any(n.endswith(".dist-info/licenses/LICENSE") for n in names)
    assert sum("storage/migrations/versions/" in n and n.endswith(".py") for n in names) >= 2
    assert not [n for n in names if n.startswith(("tests/", "datasets/", "prompts/", "suites/"))]
