"""Code from outside this repository is fixed to exact content, so it cannot change unnoticed."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FILES = [*sorted((ROOT / ".github" / "workflows").glob("*.yml")), ROOT / "action.yml"]


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.name)
def test_actions_are_pinned_to_a_commit(path: Path) -> None:
    used = re.findall(r"uses:\s*(\S+)(.*)", path.read_text("utf-8"))
    assert used
    for action, comment in used:
        if action != "./":
            assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", action), action
            assert re.fullmatch(r"\s+# v\d+\.\d+\.\d+", comment), f"{action} names no version"


def test_docker_stages_share_one_pinned_base_image() -> None:
    images = re.findall(r"(?m)^FROM (\S+)", (ROOT / "Dockerfile").read_text("utf-8"))
    assert len(images) == 2 and len(set(images)) == 1
    assert re.fullmatch(r"python:3\.13-slim-bookworm@sha256:[0-9a-f]{64}", images[0])


def test_the_weekly_check_audits_every_pinned_package_without_secrets() -> None:
    text = (ROOT / ".github" / "workflows" / "security.yml").read_text("utf-8")
    assert "schedule:" in text and "-r constraints.txt" in text
    assert "contents: read" in text and "secrets." not in text
    assert "continue-on-error" not in text
