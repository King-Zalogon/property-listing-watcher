"""web/pager.js (Issue #182): the page numbers under the All listings table; same rule as all_listings.page_window."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

PAGER = Path(__file__).resolve().parents[2] / "web" / "pager.js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def _run(expression):
    script = f'import {{ pageCount, pageWindow, PAGE_SIZES, DEFAULT_PAGE_SIZE }} from "{PAGER.as_uri()}";' \
             f"console.log(JSON.stringify({expression}));"
    out = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8")
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_sizes_are_25_50_100_and_50_is_the_default():
    assert _run("[PAGE_SIZES, DEFAULT_PAGE_SIZE]") == [[25, 50, 100], 50]


@pytest.mark.parametrize("total, size, pages", [(0, 50, 1), (1, 50, 1), (50, 50, 1), (51, 50, 2), (5988, 25, 240), (5988, 100, 60)])
def test_page_count(total, size, pages):
    assert _run(f"pageCount({total}, {size})") == pages


@pytest.mark.parametrize("current, total, expected", [
    (1, 1, [1]),
    (1, 5, [1, 2, 3, "…", 5]),
    (3, 5, [1, 2, 3, 4, 5]),
    (6, 120, [1, "…", 4, 5, 6, 7, 8, "…", 120]),
    (120, 120, [1, "…", 118, 119, 120]),
    (2, 120, [1, 2, 3, 4, "…", 120]),
])
def test_page_window(current, total, expected):
    assert _run(f"pageWindow({current}, {total})") == expected
