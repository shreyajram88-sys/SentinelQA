"""Verify the built wheel: its contents (always) and its installation and use (opt-in).

The tests at the top check the wheel-content verification of scripts/verify_wheel.py against small
wheels built in the test, so they are fast and need no network. The last test is the opt-in one.

Building a wheel and creating a virtual environment takes several minutes and needs the package
index for the pinned build backend and dependencies, so the test runs only when
SENTINELQA_VERIFY_WHEEL=1. All the checks live in scripts/verify_wheel.py, which can also be run
directly: `python scripts/verify_wheel.py [--installed-tests]`. The test passes --installed-tests,
so the repository's own tests also run against the installed wheel.
"""

import base64
import hashlib
import importlib.util
import os
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "verify_wheel.py"
RECORD = "sentinelqa-0.1.0.dist-info/RECORD"
FILES = {
    "sentinelqa/__init__.py": b"__version__ = '0.1.0'\n",
    "sentinelqa/py.typed": b"",
    "sentinelqa/storage/migrations/script.py.mako": b"<%! %>\n",
    "sentinelqa/examples/dataset.json": b"{}",
    "sentinelqa/examples/suite.json": b"{}",
    "sentinelqa/examples/prompt.json": b"{}",
    "sentinelqa/examples/degraded_prompt.json": b"{}",
    "sentinelqa-0.1.0.dist-info/METADATA": b"Name: sentinelqa\n",
}


def load() -> Any:
    spec = importlib.util.spec_from_file_location("verify_wheel", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


verify = load()


def digest(data: bytes) -> str:
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()


def make_wheel(
    folder: Path,
    files: dict[str, bytes] | None = None,
    stored: dict[str, bytes] | None = None,
    record: str | None = None,
) -> Path:
    """A small wheel. `stored` replaces file contents after RECORD was written from `files`."""
    files = FILES if files is None else files
    rows = [f"{name},{digest(data)},{len(data)}" for name, data in files.items()]
    text = record if record is not None else "\n".join([*rows, f"{RECORD},,"]) + "\n"
    path = folder / "sentinelqa-0.1.0-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in {**files, **(stored or {})}.items():
            archive.writestr(name, data)
        archive.writestr(RECORD, text)
    return path


def test_a_wheel_with_its_resources_and_a_correct_record_passes(tmp_path: Path) -> None:
    detail = verify.check_wheel_contents(make_wheel(tmp_path))
    assert "py.typed" in detail and "script.py.mako" in detail and "RECORD" in detail


@pytest.mark.parametrize(
    "missing", ["sentinelqa/py.typed", "sentinelqa/storage/migrations/script.py.mako"]
)
def test_a_wheel_without_a_required_resource_names_it(tmp_path: Path, missing: str) -> None:
    files = {name: data for name, data in FILES.items() if name != missing}
    with pytest.raises(verify.Failure, match=missing.replace(".", r"\.")):
        verify.check_wheel_contents(make_wheel(tmp_path, files))


def test_a_changed_file_is_reported_as_a_hash_mismatch(tmp_path: Path) -> None:
    wheel = make_wheel(tmp_path, stored={"sentinelqa/__init__.py": b"__version__ = '9.9.9'\n"})
    with pytest.raises(verify.Failure, match=r"sentinelqa/__init__\.py.*hash"):
        verify.check_wheel_contents(wheel)


def test_a_wrong_size_in_record_is_reported(tmp_path: Path) -> None:
    data = FILES["sentinelqa/__init__.py"]
    rows = [f"{n},{digest(d)},{len(d)}" for n, d in FILES.items() if n != "sentinelqa/__init__.py"]
    record = "\n".join(
        [*rows, f"sentinelqa/__init__.py,{digest(data)},{len(data) + 1}", f"{RECORD},,"]
    )
    with pytest.raises(verify.Failure, match=r"sentinelqa/__init__\.py.*size"):
        verify.check_wheel_contents(make_wheel(tmp_path, record=record + "\n"))


def test_a_file_missing_from_record_is_reported(tmp_path: Path) -> None:
    wheel = make_wheel(tmp_path, stored={"sentinelqa/extra.py": b"x = 1\n"})
    with pytest.raises(verify.Failure, match=r"sentinelqa/extra\.py.*not listed"):
        verify.check_wheel_contents(wheel)


def test_a_record_entry_without_a_file_is_reported(tmp_path: Path) -> None:
    rows = [f"{n},{digest(d)},{len(d)}" for n, d in FILES.items()]
    record = "\n".join([*rows, f"sentinelqa/gone.py,{digest(b'')},0", f"{RECORD},,"]) + "\n"
    with pytest.raises(verify.Failure, match=r"sentinelqa/gone\.py.*not in the wheel"):
        verify.check_wheel_contents(make_wheel(tmp_path, record=record))


def test_record_must_list_itself_without_a_hash_or_size(tmp_path: Path) -> None:
    rows = [f"{n},{digest(d)},{len(d)}" for n, d in FILES.items()]
    with pytest.raises(verify.Failure, match="RECORD.*itself"):
        verify.check_wheel_contents(make_wheel(tmp_path, record="\n".join(rows) + "\n"))
    own = f"{RECORD},{digest(b'x')},1"
    with pytest.raises(verify.Failure, match="RECORD.*no hash or size"):
        verify.check_wheel_contents(make_wheel(tmp_path, record="\n".join([*rows, own]) + "\n"))


def test_a_hash_that_is_not_sha256_is_rejected(tmp_path: Path) -> None:
    rows = [f"{n},md5=abc,{len(d)}" for n, d in FILES.items()]
    record = "\n".join([*rows, f"{RECORD},,"]) + "\n"
    with pytest.raises(verify.Failure, match="sha256"):
        verify.check_wheel_contents(make_wheel(tmp_path, record=record))


@pytest.mark.skipif(
    os.environ.get("SENTINELQA_VERIFY_WHEEL") != "1",
    reason="set SENTINELQA_VERIFY_WHEEL=1 to build and verify the installed wheel",
)
def test_a_freshly_built_wheel_installs_and_works_without_the_checkout() -> None:
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "--installed-tests"],
        capture_output=True,
        text=True,
        timeout=2700,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    print(done.stdout)
    assert "INSTALLED WHEEL VERIFIED" in done.stdout
    assert "PASS  wheel contents" in done.stdout
    assert "installed test suite" in done.stdout
