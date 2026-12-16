"""The version is declared in three places; they must not drift apart."""

import ast
import importlib.util
import tomllib
from pathlib import Path

import sentinelqa

ROOT = Path(__file__).resolve().parents[2]


def api_version() -> str:
    """The `version` given to `FastAPI(...)`, read from the source without importing the app."""
    spec = importlib.util.find_spec("sentinelqa.api.main")
    assert spec is not None and spec.origin is not None
    tree = ast.parse(Path(spec.origin).read_text("utf-8"))
    versions = [
        keyword.value.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "FastAPI"
        for keyword in node.keywords
        if keyword.arg == "version"
        and isinstance(keyword.value, ast.Constant)
        and isinstance(keyword.value.value, str)
    ]
    assert len(versions) == 1, "expected exactly one FastAPI(version='...') call"
    return versions[0]


def test_the_package_version_matches_the_project_metadata() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
    assert project["version"] == sentinelqa.__version__


def test_the_api_version_matches_the_package_version() -> None:
    assert api_version() == sentinelqa.__version__
