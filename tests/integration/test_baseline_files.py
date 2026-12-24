"""A baseline exported to a file can be compared against in another, empty database."""

import json
from pathlib import Path
from typing import Any

import pytest

from sentinelqa.cli.commands import main
from sentinelqa.core.config import get_settings
from sentinelqa.workflows import EXAMPLES

INPUTS = ["--dataset", "evals/dataset.json", "--suite", "evals/suite.json"]
PROMPT = ["--prompt", "evals/prompt.json"]
FILE = "evals/baseline.json"


def use_database(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///./{name}.db")
    get_settings.cache_clear()


@pytest.fixture
def exported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The file, exported from one database, with a second and empty database selected."""
    monkeypatch.setenv("STORE_RESPONSE_CONTENT", "true")
    use_database(monkeypatch, "first")
    assert main(["init"]) == 0
    assert main(["run", *INPUTS, *PROMPT, "--set-baseline", "main"]) == 0
    assert main(["baseline", "export", "main", "--output", FILE]) == 0
    use_database(monkeypatch, "second")
    return tmp_path / FILE


def edit(path: Path, change: Any) -> None:
    document = json.loads(path.read_text("utf-8"))
    change(document)
    path.write_text(json.dumps(document), "utf-8")


def test_an_imported_baseline_gives_the_same_verdicts(exported: Path) -> None:
    assert main(["baseline", "import", FILE]) == 0
    assert main(["run", *INPUTS, *PROMPT, "--baseline", "main"]) == 0
    Path("evals/worse.json").write_text(
        (EXAMPLES / "degraded_prompt.json").read_text("utf-8"), "utf-8"
    )
    assert main(["run", *INPUTS, "--prompt", "evals/worse.json", "--baseline", "main"]) == 1


def test_the_file_never_holds_model_answers(exported: Path) -> None:
    results = json.loads(exported.read_text("utf-8"))["results"]
    assert len(results) == 16
    assert all(r["generation"]["text"] == "" for r in results)
    assert all(score["detail"] is None for r in results for score in r["scores"])


def test_importing_the_same_file_again_changes_nothing(exported: Path) -> None:
    assert main(["baseline", "import", FILE]) == 0
    assert main(["baseline", "import", FILE]) == 0


def test_import_needs_replace_to_move_an_existing_baseline(exported: Path) -> None:
    assert main(["run", *INPUTS, *PROMPT, "--set-baseline", "main"]) == 0
    assert main(["baseline", "import", FILE]) == 3
    assert main(["baseline", "import", FILE, "--replace"]) == 0


def test_export_does_not_overwrite_without_replace(
    exported: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_database(monkeypatch, "first")
    before = exported.read_bytes()
    assert main(["baseline", "export", "main", "--output", FILE]) == 3
    assert main(["baseline", "export", "main", "--output", FILE, "--replace"]) == 0
    assert exported.read_bytes() == before


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d["results"].pop(),
        lambda d: d["results"][0]["scores"][0].update(passed=False),
        lambda d: d["dataset"]["cases"].pop(),
        lambda d: d.update(format=99),
        lambda d: d.pop("run"),
    ],
)
def test_an_edited_file_is_rejected_and_nothing_is_stored(
    exported: Path, change: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    edit(exported, change)
    assert main(["baseline", "import", FILE]) == 3
    assert "baseline file" in capsys.readouterr().err
    assert main(["run", *INPUTS, *PROMPT, "--baseline", "main"]) == 3


@pytest.mark.parametrize("content", [None, "not json", "[]"])
def test_an_unreadable_file_is_an_error(
    tmp_path: Path, content: str | None, capsys: pytest.CaptureFixture[str]
) -> None:
    if content is not None:
        (tmp_path / "b.json").write_text(content, "utf-8")
    assert main(["baseline", "import", "b.json"]) == 3
    assert "baseline file" in capsys.readouterr().err


def test_exporting_an_unknown_baseline_writes_nothing(tmp_path: Path) -> None:
    assert main(["baseline", "export", "nope", "--output", "b.json"]) == 3
    assert not (tmp_path / "b.json").exists()


def test_saving_a_mostly_failing_baseline_warns(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["init"]) == 0
    assert main(["run", *INPUTS, *PROMPT, "--set-baseline", "good"]) == 0
    assert "warning" not in capsys.readouterr().err
    dataset = tmp_path / "evals" / "dataset.json"
    document = json.loads(dataset.read_text("utf-8"))
    for case in document["cases"]:
        case["expected"] = "something else"
    dataset.write_text(json.dumps(document), "utf-8")
    assert main(["run", *INPUTS, *PROMPT, "--set-baseline", "bad"]) == 0
    assert "warning: only 0.0% of the cases passed" in capsys.readouterr().err
