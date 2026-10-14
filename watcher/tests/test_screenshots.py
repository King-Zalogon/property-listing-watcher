"""seed_demo safety + demo data, and the screenshot_ui pipeline end to end."""
import importlib.util
import os
from unittest import mock

import pytest
from django.core.management import CommandError, call_command

from watcher.devtools.demo_data import build_demo_data
from watcher.devtools.screenshots import Shot, _screenshot, write_report
from watcher.models import DuplicateFlag, Listing, RosterCandidate, Site
from watcher.services.matching import all_matches


@pytest.mark.django_db
def test_seed_demo_refuses_the_real_database(settings):
    with mock.patch.dict(settings.DATABASES["default"], NAME=settings.BASE_DIR / "db.sqlite3"):
        with pytest.raises(CommandError, match="Refusing"):
            call_command("seed_demo")
    assert not Site.objects.exists()


@pytest.mark.django_db
def test_demo_data_covers_every_page_state():
    build_demo_data()
    matches = all_matches()
    assert len(matches) == 9                      # in-range listings across both searches
    # One flat on two sites (Issue #232): linked automatically, and a pair waiting for review.
    assert set(DuplicateFlag.objects.values_list("status", flat=True)) == {"auto", "pending"}
    assert any(len(m.searches) == 2 for m in matches)
    assert any(m.is_new for m in matches)
    assert any(m.price_change for m in matches)
    assert any(m.converted for m in matches)      # ARS listing
    assert any(m.status == "reserved" for m in matches)
    assert any(m.seen for m in matches)
    assert Site.objects.filter(health__paused=True).exists()
    assert Site.objects.filter(enabled=False).exists()
    assert DuplicateFlag.objects.filter(status="pending").count() == 1
    assert RosterCandidate.objects.filter(status="needs_review").count() == 2
    assert Listing.objects.count() == 12


def test_write_report_lists_findings(tmp_path):
    shots = [
        Shot("demo", "matches", "mobile", "dark", "demo/matches--mobile--dark.png", status=200),
        Shot("demo", "sites", "mobile", "dark", "demo/sites--mobile--dark.png", status=200,
             console_errors=["boom"], findings={"overflow": ["page scrolls horizontally"]}),
    ]
    write_report(shots, tmp_path)
    md = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "2 screenshot(s), 2 automated finding(s)" in md
    assert "## demo/sites--mobile--dark.png" in md
    assert "Console error: boom" in md
    assert "page scrolls horizontally" in md
    assert (tmp_path / "report.json").exists()


def _chromium_available():
    if importlib.util.find_spec("playwright") is None:
        return False
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as pw:
            pw.chromium.launch(
                executable_path=os.environ.get("PW_CHROMIUM_EXECUTABLE") or None).close()
        return True
    except Exception:
        return False


@pytest.mark.skipif(os.environ.get("PW_SKIP_BROWSER_TESTS") == "1" or not _chromium_available(),
                    reason="Playwright/Chromium not installed")
def test_screenshot_ui_end_to_end(tmp_path):
    # Runs its own migrate/seed/runserver in a subprocess against a temp DB,
    # so it needs no pytest DB access.
    out = tmp_path / "shots"
    call_command("screenshot_ui", "--out", str(out), "--pages", "login", "matches",
                 "--viewports", "mobile", "--themes", "light", "--strict")
    assert (out / "demo" / "matches--mobile--light.png").stat().st_size > 10_000
    assert (out / "demo" / "login--mobile--light.png").exists()
    assert "2 screenshot(s)" in (out / "report.md").read_text(encoding="utf-8")


@pytest.mark.django_db
def test_demo_data_includes_run_history():
    from watcher.models import ManualRunRequest, WatchRun
    from watcher.services.run_log import freshness

    build_demo_data()
    assert WatchRun.objects.count() == 4 + 8      # + Hakim's daily history for its health page (#225)
    assert WatchRun.objects.filter(status=WatchRun.Status.PARTIAL).exists()
    active = WatchRun.objects.get(status=WatchRun.Status.RUNNING)
    assert active.current_site == "Elite Propiedades"
    assert active.site_runs.count() == 2
    assert ManualRunRequest.objects.get(watch_run=active).status == ManualRunRequest.Status.RUNNING
    assert freshness()["stale"] is False
    from watcher.models import Site
    from watcher.services.site_trends import degraded_sites
    hakim = Site.objects.get(name="Hakim Propiedades")
    assert [i.metric for i in degraded_sites([hakim])[hakim.id]] == ["area"]


def test_compare_flags_changed_new_and_same(tmp_path):
    Image = pytest.importorskip("PIL.Image")
    from watcher.devtools.screenshots import compare

    base, out = tmp_path / "base", tmp_path / "out"
    for d in (base / "demo", out / "demo"):
        d.mkdir(parents=True)
    Image.new("RGB", (40, 40), "white").save(base / "demo" / "same.png")
    Image.new("RGB", (40, 40), "white").save(out / "demo" / "same.png")
    Image.new("RGB", (40, 40), "white").save(base / "demo" / "changed.png")
    img = Image.new("RGB", (40, 40), "white")
    img.paste(Image.new("RGB", (10, 10), "black"), (0, 0))
    img.save(out / "demo" / "changed.png")
    Image.new("RGB", (40, 40), "white").save(out / "demo" / "new.png")

    shots = [Shot("demo", n, "desktop", "light", f"demo/{n}.png") for n in ("same", "changed", "new")]
    compare(shots, out, base)
    by_name = {s.page: s for s in shots}
    assert by_name["same"].visual == "same"
    assert by_name["changed"].visual == "changed"
    assert by_name["changed"].changed_pct == 6.25          # 100 of 1600 px
    assert (out / by_name["changed"].diff_path).exists()
    assert by_name["new"].visual == "new"

    write_report(shots, out)
    md = (out / "report.md").read_text(encoding="utf-8")
    assert "## Visual changes vs baseline" in md
    assert "6.25% of pixels changed" in md
    assert "demo/new.png): new (no baseline)" in md


class _FlakyPage:
    """Fake Playwright page: raises the queued errors, then succeeds."""

    def __init__(self, *errors):
        self.errors = list(errors)
        self.calls = 0

    def screenshot(self, **kwargs):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)


def test_screenshot_retries_once_on_transient_capture_error(tmp_path):
    page = _FlakyPage(RuntimeError("Protocol error (Page.captureScreenshot): Unable to capture screenshot"))
    logged = []
    _screenshot(page, tmp_path / "x.png", logged.append, pause=0)
    assert page.calls == 2
    assert logged and "retrying x.png" in logged[0]


def test_screenshot_does_not_retry_other_errors(tmp_path):
    page = _FlakyPage(RuntimeError("Target page, context or browser has been closed"))
    with pytest.raises(RuntimeError, match="closed"):
        _screenshot(page, tmp_path / "x.png", lambda _: None, pause=0)
    assert page.calls == 1


def test_screenshot_gives_up_after_one_retry(tmp_path):
    err = "Unable to capture screenshot"
    page = _FlakyPage(RuntimeError(err), RuntimeError(err))
    with pytest.raises(RuntimeError, match=err):
        _screenshot(page, tmp_path / "x.png", lambda _: None, pause=0)
    assert page.calls == 2
