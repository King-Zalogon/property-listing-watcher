"""The web viewer's pure logic (Issue #226): its JS unit tests, and the rules it shares with Python.

Two rules live twice, once in web/*.js for the viewer and once in Python for the local app: the
page window under a table and the chart's axis ticks. The agency-URL form is shared as well. These
tests run the JS through Node (already needed by ``check.sh``) and compare it with the Python twin
over a grid of inputs, so the two cannot drift apart unnoticed."""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from watcher.services.agency_list import normalize_url
from watcher.services.all_listings import page_window
from watcher.services.price_history import nice_ticks

REPO = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(
    NODE is None and not os.environ.get("PW_REQUIRE_CLOUDSTACK"),
    reason="Node.js not installed (check.sh requires it)")


def _js(script):
    """Run an ES-module snippet from the repo root and return its JSON output."""
    out = subprocess.run([NODE or "node", "--input-type=module", "-e", script], cwd=REPO,
                         capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(out.stdout)


def test_the_js_unit_tests_pass():
    out = subprocess.run([NODE or "node", "--test", "watcher/tests/js/web_logic.test.mjs"], cwd=REPO,
                         capture_output=True, text=True, encoding="utf-8")
    assert out.returncode == 0, out.stdout[-4000:] + out.stderr[-2000:]
    assert re.search(r"(?m)^(# |ℹ )fail 0$", out.stdout)      # TAP on Linux, the spec reporter on Windows


def test_page_window_is_the_same_rule_in_js_and_python():
    cases = [(c, n) for n in range(1, 25) for c in range(1, n + 1)] + [(6, 120), (60, 120), (120, 120)]
    js = _js("import { pageWindow } from './web/pager.js';"
             f"console.log(JSON.stringify({json.dumps(cases)}.map(([c, n]) => pageWindow(c, n))));")
    for (current, total), got in zip(cases, js, strict=True):
        assert got == ["…" if p is None else p for p in page_window(current, total)], (current, total)


def test_axis_ticks_are_the_same_rule_in_js_and_python():
    cases = [(60000, 80000), (100000, 100000), (1, 7), (92000, 135500), (0.5, 0.9), (123456, 987654),
             (45000, 47250), (0, 0), (250000, 1250000), (79900, 80100)]
    js = _js("import { niceTicks } from './web/chart.js';"
             f"console.log(JSON.stringify({json.dumps(cases)}.map(([lo, hi]) => niceTicks(lo, hi))));")
    for (lo, hi), got in zip(cases, js, strict=True):
        assert got == pytest.approx(nice_ticks(lo, hi), rel=1e-9, abs=1e-6), (lo, hi)


def test_agency_urls_normalize_the_same_way_in_js_and_python():
    """For the URLs both accept (the JS is also stricter: no spaces, other schemes or credentials)."""
    cases = ["hakimprop.com.ar", "http://www.Hakimprop.com.ar/", "https://WWW.mandia.com.ar/venta/",
             "www.example.com.ar/a/b//", "https://site.com.ar:8443/x", "Inmo.COM.ar?ref=1#top"]
    js = _js("import { normalizeAgencyUrl } from './web/agency-list.js';"
             f"console.log(JSON.stringify({json.dumps(cases)}.map(normalizeAgencyUrl)));")
    assert js == [normalize_url(u) for u in cases]
