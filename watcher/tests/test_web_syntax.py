"""Every web/*.js parses as an ES module (Issue #225).

``node --check web/app.js`` is not enough: without ``"type": "module"`` Node checks a ``.js`` file as a classic
script and, on current versions, exits 0 even when the module has a syntax error (this is how a viewer that did not
parse reached ``main`` once). Feeding the file through stdin with ``--input-type=module`` does parse it as a module.
"""
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[2] / "web"
NODE = shutil.which("node")
FILES = sorted(p for p in WEB.glob("*.js") if p.name != "config.js") if WEB.exists() else []

pytestmark = pytest.mark.skipif(NODE is None, reason="node not installed")


def _parse_as_module(source):
    return subprocess.run([NODE, "--input-type=module", "--check"], input=source, capture_output=True, text=True,
                          encoding="utf-8")


@pytest.mark.parametrize("path", FILES, ids=[p.name for p in FILES])
def test_the_file_parses_as_an_es_module(path):
    out = _parse_as_module(path.read_text(encoding="utf-8"))
    assert out.returncode == 0, f"{path.name}: {out.stderr[:600]}"


def test_the_check_really_rejects_a_syntax_error():
    assert _parse_as_module("export const a = (1 + 2));\n").returncode != 0
    assert _parse_as_module("export const a = (1 + 2);\n").returncode == 0
