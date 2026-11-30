"""Issue #106: the "Back to Zalonline" button of the web viewer (offline markup checks; the browser behaviour
is in test_web_viewer.py)."""
import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web"
PORTAL = "https://zalonline.vercel.app/"


def test_the_signed_in_header_menu_has_a_link_to_the_portal_root():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    links = re.findall(r'<a\b[^>]*href="https://zalonline\.vercel\.app/"[^>]*>([^<]*)</a>', html)
    assert links == ["Back to Zalonline"]
    tag = re.search(r'<a\b[^>]*href="https://zalonline\.vercel\.app/"[^>]*>', html).group(0)
    assert 'role="menuitem"' in tag                  # an item of the header menu (with Feedback, Account, Sign out)
    assert "target=" not in tag                      # same tab: the portal chooses dashboard or login
    assert "onclick" not in tag                      # a plain anchor: keyboard and screen-reader friendly


def test_the_sign_in_and_unconfigured_screens_offer_it_too():
    js = (WEB / "shell.js").read_text(encoding="utf-8")
    assert f'const ZALONLINE_WORKSPACE_URL = "{PORTAL}";' in js
    body = js[js.index("function workspaceLink"):js.index("// ---- new matches badge")]
    assert 'href: ZALONLINE_WORKSPACE_URL' in body and 't("nav.back")' in body
    for screen in ("function renderUnconfigured", "function renderLogin"):
        start = js.index(screen)
        end = js.index("\nfunction ", start + 10) if "\nfunction " in js[start + 10:] else len(js)
        assert "workspaceLink()" in js[start:end], screen


def test_the_link_does_not_touch_the_session():
    js = (WEB / "shell.js").read_text(encoding="utf-8")
    body = js[js.index("function workspaceLink"):js.index("// ---- new matches badge")]
    assert "signOut" not in body and "saveSession" not in body and "fetch(" not in body
