"""The baseline kept in this repository still matches its dataset, suite and prompt.

If a deliberate change to those files breaks this, save a new baseline with `sentinelqa run
--set-baseline customer-support` and `sentinelqa baseline export --replace`.
"""

from pathlib import Path

import pytest

from sentinelqa.cli.commands import main
from sentinelqa.core.config import get_settings

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(("prompt", "exit_code"), [("baseline", 0), ("degraded", 1)])
def test_prompts_compared_with_the_stored_baseline(prompt: str, exit_code: int) -> None:
    get_settings.cache_clear()
    assert main(["baseline", "import", str(ROOT / "baselines" / "customer_support.json")]) == 0
    arguments = {
        "--dataset": ROOT / "datasets" / "golden" / "customer_support.json",
        "--suite": ROOT / "suites" / "customer_support.json",
        "--prompt": ROOT / "prompts" / "customer_classifier" / f"{prompt}.json",
        "--baseline": "customer-support",
    }
    flat = [str(part) for pair in arguments.items() for part in pair]
    assert main(["run", "--provider", "mock", *flat]) == exit_code
