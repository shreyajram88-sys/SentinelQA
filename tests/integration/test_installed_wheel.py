"""Build the wheel, install it into a clean environment and use it (opt-in).

Building a wheel and creating a virtual environment takes several minutes and needs the package
index for the pinned build backend and dependencies, so the test runs only when
SENTINELQA_VERIFY_WHEEL=1. All the checks live in scripts/verify_wheel.py, which can also be run
directly: `python scripts/verify_wheel.py [--installed-tests]`. The test passes --installed-tests,
so the repository's own tests also run against the installed wheel.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "verify_wheel.py"

pytestmark = pytest.mark.skipif(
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
    assert "installed test suite" in done.stdout
