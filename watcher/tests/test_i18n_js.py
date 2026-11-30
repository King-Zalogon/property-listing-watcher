"""web/i18n.js (Issue #163): both languages say the same things, and placeholders are filled."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

I18N = Path(__file__).resolve().parents[2] / "web" / "i18n.js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def _node(expression, load_all=True):
    script = f'import {{ DICT, t, getLang, getLocale, LOCALES, DEFAULT_LANG, LANGS, loadLang }} from "{I18N.as_uri()}";' \
             f"{'await Promise.all(LANGS.map(loadLang));' if load_all else ''}" \
             f"console.log(JSON.stringify({expression}));"
    out = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script],
                         capture_output=True, text=True, encoding="utf-8")
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_spanish_is_the_default_and_both_languages_exist():
    assert _node("[DEFAULT_LANG, LANGS, getLang()]") == ["es", ["es", "en"], "es"]


def test_locale_mapping_and_viewer_copy_cover_each_section():
    assert _node('[LOCALES, getLocale("es"), getLocale("en")]') == [
        {"es": "es-AR", "en": "en-US"}, "es-AR", "en-US"
    ]
    keys = _node("Object.keys(DICT.es)")
    for key in ("nav.matches", "all.title", "listing.price_history", "listing.fact.title",
                "listing.fact.provenance", "listing.fact.garage_no", "sites.title", "requests.title",
                "searches.title", "time.days_many", "chart.caption", "footer.copy"):
        assert key in keys


def test_every_text_exists_in_both_languages():
    dicts = _node("DICT")
    assert set(dicts["es"]) == set(dicts["en"])
    assert all(dicts["es"][k].strip() and dicts["en"][k].strip() for k in dicts["es"])


def test_placeholders_match_between_the_languages():
    dicts = _node("DICT")
    for key in dicts["es"]:
        assert sorted(re.findall(r"\{(\w+)\}", dicts["es"][key])) == sorted(re.findall(r"\{(\w+)\}", dicts["en"][key])), key


def test_t_fills_placeholders_and_falls_back():
    assert _node('t("start.err.number", { label: "Precio" }, "es")') == "Precio tiene que ser un número."
    assert _node('t("start.err.number", { label: "Price" }, "en")') == "Price must be a number."
    assert _node('t("account.signed", {}, "en")') == "Signed in as {email}. Your account itself is managed in Zalonline."   # unknown stays visible
    assert _node('t("no.such.key")') == "no.such.key"


def test_only_the_active_language_is_loaded_until_asked():
    assert _node("Object.keys(DICT)", load_all=False) == ["es"]
    assert _node('(await loadLang("en"), Object.keys(DICT))', load_all=False) == ["es", "en"]
    assert _node('t("nav.menu")', load_all=False) == _node('t("nav.menu", {}, "es")')
