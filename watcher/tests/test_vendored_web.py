"""The vendored web libraries are exactly what their README says (Issue #227)."""
import base64
import hashlib
import re
from pathlib import Path

VENDOR = Path(__file__).resolve().parents[2] / "web" / "vendor" / "leaflet"


def _sri(path):
    return "sha256-" + base64.b64encode(hashlib.sha256(path.read_bytes()).digest()).decode()


def test_leaflet_files_match_the_hashes_the_readme_records():
    readme = (VENDOR / "README.md").read_text(encoding="utf-8")
    recorded = dict(re.findall(r"`(leaflet\.(?:js|css))`\s+`(sha256-[A-Za-z0-9+/=]+)`", readme))
    assert set(recorded) == {"leaflet.js", "leaflet.css"}
    for name, sri in recorded.items():
        assert _sri(VENDOR / name) == sri, name


def test_leaflet_keeps_its_licence_and_the_pages_load_it_from_this_origin():
    assert "BSD 2-Clause" in (VENDOR / "LICENSE").read_text(encoding="utf-8")
    html = (VENDOR.parents[1] / "index.html").read_text(encoding="utf-8")
    assert 'src="vendor/leaflet/leaflet.js"' in html and 'href="vendor/leaflet/leaflet.css"' in html
