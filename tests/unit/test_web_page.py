"""The public page (docs/index.html) shows the stored real result and loads nothing else."""

import json
import re
from collections import Counter
from pathlib import Path

DOCS = Path(__file__).resolve().parents[2] / "docs"


def page() -> str:
    return (DOCS / "index.html").read_text("utf-8")


def test_the_result_on_the_page_is_the_stored_report() -> None:
    report = json.loads((DOCS / "sample_report" / "real_model_regression.json").read_text("utf-8"))
    total = Counter(case["category"] for case in report["cases"])
    failed = Counter(case["category"] for case in report["cases"] if case["status"] == "failed")
    rows = re.findall(r'<tr data-category="(\w+)">(.*?)</tr>', page(), re.S)
    assert {name for name, _ in rows} == set(total)
    for name, row in rows:
        assert row.count('class="ok"') == total[name] - failed[name], name
        assert row.count('class="bad"') == failed[name], name
        assert f"{total[name] - failed[name]} of {total[name]}" in row
    assert f"p = {report['explanation']['metrics'][0]['p_value']:.3g}" in page()


def test_the_page_loads_nothing_from_other_sites_and_runs_no_script() -> None:
    assert "default-src 'none'" in page()
    assert not re.search(r"<(script|iframe|form|link|img)\b|@import|url\(", page())


def test_every_local_link_on_the_page_exists() -> None:
    links = re.findall(r'href="([^"]+)"', page())
    local = [link for link in links if not link.startswith(("https://", "#"))]
    assert local
    for link in local:
        assert (DOCS / link).is_file(), link
    for anchor in (link[1:] for link in links if link.startswith("#")):
        assert f'id="{anchor}"' in page()


def test_the_page_is_served_as_it_is() -> None:
    assert (DOCS / ".nojekyll").is_file()
