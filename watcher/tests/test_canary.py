"""Canary crawl (Issue #250): one catalog page per site between full runs, to catch a redesign early."""
import re
from io import StringIO

import httpx
import pytest
from django.core.management import call_command

from watcher.fetch.fetcher import Fetcher
from watcher.models import Notification, Platform, Site, SiteDrift, SiteHealth
from watcher.services import canary, health_alerts

from .conftest import BASE_URL, fixture

pytestmark = pytest.mark.django_db


def _rename(html):
    return re.sub(r'class="([^"]*)"', lambda m: 'class="' + " ".join(c + "-v2" for c in m.group(1).split()) + '"', html)


class _Web:
    """Serves the Tokko fixtures at BASE_URL and counts the requests that reach the 'site'."""

    def __init__(self, page1=None):
        self.page1 = page1 or fixture("venta_page1.html")
        self.requests = []

    def fetcher(self):
        def respond(request):
            path = request.url.path + (f"?{request.url.query.decode()}" if request.url.query else "")
            self.requests.append(path)
            if path == "/robots.txt":
                return httpx.Response(404, text="")
            body = {"/Venta": self.page1, "/Venta?p=2": fixture("venta_p2.html")}.get(path, fixture("venta_end.html"))
            return httpx.Response(200, text=body, headers={"content-type": "text/html"})
        return Fetcher("t", delay_seconds=0, max_retries=1, transport=httpx.MockTransport(respond))


@pytest.fixture
def site():
    s = Site.objects.create(name="Hakim", base_url=BASE_URL, platform=Platform.TOKKO)
    SiteHealth.objects.create(site=s)
    return s


def test_the_canary_reads_only_the_first_catalog_page_and_records_its_shape(site):
    web = _Web()
    fetcher = web.fetcher()
    [result] = canary.run_canary(fetcher)
    fetcher.close()
    assert web.requests == ["/robots.txt", "/Venta"]                       # one page, not the whole walk
    assert result.url.endswith("/Venta") and result.similarity == 1.0 and not result.flagged
    assert SiteDrift.objects.get(site=site).baseline_shape


def test_a_redesign_is_flagged_by_the_canary_and_a_canary_never_adopts_the_new_structure(site):
    first = _Web()
    fetcher = first.fetcher()
    canary.run_canary(fetcher)
    fetcher.close()
    web = _Web(_rename(fixture("venta_page1.html")))
    for _ in range(4):                                                      # more than the 3 clean runs that adopt
        fetcher = web.fetcher()
        [result] = canary.run_canary(fetcher)
        fetcher.close()
    assert result.flagged and result.similarity < 0.3
    row = SiteDrift.objects.get(site=site)
    assert row.flagged and row.candidate_runs == 0


def test_paused_and_disabled_sites_are_skipped_and_one_failure_does_not_stop_the_others(site):
    paused = Site.objects.create(name="Pausada", base_url="https://p.test", platform=Platform.TOKKO)
    SiteHealth.objects.create(site=paused, paused=True)
    Site.objects.create(name="Apagada", base_url="https://a.test", platform=Platform.TOKKO, enabled=False)
    broken = Site.objects.create(name="Rota", base_url="https://r.test", platform=Platform.OTHER)
    web = _Web()
    fetcher = web.fetcher()
    results = {r.site.name: r for r in canary.run_canary(fetcher)}
    fetcher.close()
    assert set(results) == {"Hakim", "Rota"}
    assert results["Hakim"].similarity == 1.0
    assert "NotImplementedError" in results["Rota"].note and broken.pk                 # no adapter: noted, not raised


def test_the_command_checks_alerts_once_and_says_when_a_crawl_is_running(site, monkeypatch):
    from watcher.management.commands import canary as command
    from watcher.services import crawl_lock

    class Notifier:
        sent = []

        def send(self, subject, items):
            Notifier.sent.extend(items)

    monkeypatch.setattr(health_alerts, "build_notifier", lambda: Notifier())
    web = _Web()
    monkeypatch.setattr(command, "build_fetcher", web.fetcher)
    out = StringIO()
    call_command("canary", stdout=out)
    assert "[Hakim] 100% like usual: ok" in out.getvalue() and "1 site(s) checked, 0 flagged." in out.getvalue()

    web = _Web(_rename(fixture("venta_page1.html")))
    monkeypatch.setattr(command, "build_fetcher", web.fetcher)
    out = StringIO()
    call_command("canary", stdout=out)
    assert "STRUCTURE CHANGED" in out.getvalue() and "1 flagged." in out.getvalue()
    assert [i.title for i in Notifier.sent] == ["STRUCTURE CHANGED: Hakim"]
    assert Notification.objects.filter(kind="drift", key=str(site.pk)).exists()
    out = StringIO()
    call_command("canary", stdout=out)                                      # still flagged: no second alert
    assert len(Notifier.sent) == 1 and "drift alerts: no change" in out.getvalue()

    monkeypatch.setattr(crawl_lock, "hold", lambda *a, **k: (_ for _ in ()).throw(crawl_lock.CrawlBusy({"pid": 1})))
    out = StringIO()
    call_command("canary", stdout=out)
    assert "Skipping this canary" in out.getvalue()
