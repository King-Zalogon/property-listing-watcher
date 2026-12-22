"""Real ingest and robots on an offline, validator-aware transport."""
from datetime import timedelta

import httpx
import pytest
from django.utils import timezone

from watcher.fetch.fetcher import Fetcher, RobotsDisallowed
from watcher.models import CatalogCache, ListingStatus, Platform, Site
from watcher.platforms import catalog, conditional
from watcher.services.ingest import ingest_site

from .conftest import BASE_URL, fixture

pytestmark = pytest.mark.django_db
DATE = "Mon, 02 Jan 2023 00:00:00 GMT"


class Source:
    def __init__(self):
        self.calls = []
        self.pages = {1: fixture("venta_page1.html"), 2: fixture("venta_p2.html"), 3: fixture("venta_end.html")}
        self.validators = {1: {"ETag": '"one"'}, 2: {"Last-Modified": DATE}, 3: {"ETag": 'W/"end"'}}
        self.robots = "User-agent: *\nAllow: /"
        self.unexpected = False
        self.stale = False

    def respond(self, req):
        tag = req.headers.get("if-none-match") or req.headers.get("if-modified-since")
        if req.url.path == "/robots.txt":
            self.calls.append((0, tag))
            return httpx.Response(200, text=self.robots)
        page = int(req.url.params.get("p", "1"))
        self.calls.append((page, tag))
        if self.unexpected:
            self.unexpected = False
            return httpx.Response(304)
        headers = self.validators[page]
        if tag and tag in headers.values():
            return httpx.Response(304, headers={"etag": '"conflict"'} if self.stale else headers)
        return httpx.Response(200, text=self.pages[page], headers=headers)

    def crawl(self, site, *, full=False, agent="fixture"):
        self.calls.clear()
        with Fetcher(agent, delay_seconds=0, max_retries=1, transport=httpx.MockTransport(self.respond)) as fetcher:
            fetcher.full_catalog = full
            return ingest_site(site, fetcher=fetcher)


@pytest.fixture
def site(settings, tmp_path):
    settings.WATCHER = {**settings.WATCHER, "SNAPSHOT_DIR": tmp_path, "DELIST_AFTER_MISSES": 1}
    return Site.objects.create(name="Example", base_url=BASE_URL, platform=Platform.TOKKO)


def test_incremental_and_later_change(site):
    source = Source()
    cold = source.crawl(site)
    warm = source.crawl(site)
    assert source.calls == [(0, None), (1, '"one"'), (2, DATE), (3, 'W/"end"')]
    assert cold.complete and warm.complete and cold.seen == warm.seen == 40
    assert warm.quality_metrics["validated_pages"] == 3
    assert warm.quality_metrics["transferred_bytes"] == len(source.robots)
    assert cold.quality_metrics["transferred_bytes"] == len(source.robots) + sum(len(x.encode()) for x in source.pages.values())
    assert cold.requests_attempted == warm.requests_attempted == 4
    for name, report in [("cold", cold), ("warm", warm)]:
        print(name, report.requests_attempted, report.quality_metrics["transferred_bytes"], report.duration_seconds)
    source.pages[2] = source.pages[2].replace("USD90.000", "USD80.000")
    source.validators[2] = {"ETag": '"updated"'}
    result = source.crawl(site)
    assert result.complete and result.quality_metrics["validated_pages"] == 2
    assert result.price_changes and source.calls[-1][0] == 3


def test_miss_requires_full_reconciliation(site):
    source = Source()
    source.crawl(site)
    source.pages[2] = source.pages[3]
    source.validators[2] = {"ETag": '"shorter"'}
    result = source.crawl(site)
    assert source.calls == [(0, None), (1, '"one"'), (2, DATE), (1, None), (2, None)]
    assert result.complete and site.listings.filter(status=ListingStatus.DELISTED).count() == 20
    assert len(CatalogCache.objects.get(site=site).entries) == 2


def test_invalid_304_retries_unconditionally(site):
    source = Source()
    source.unexpected = True
    assert source.crawl(site).seen == 40
    assert source.calls[1:3] == [(1, None), (1, None)]
    source.stale = True
    assert source.crawl(site).seen == 40
    assert source.calls[1:5] == [(1, '"one"'), (1, None), (2, DATE), (2, None)]
    cache = CatalogCache.objects.get(site=site)
    for entry in cache.entries.values():
        entry["page"]["meta"]["corrupt"] = True
    cache.save()
    assert source.crawl(site).seen == 40
    assert all(tag is None for _, tag in source.calls)


@pytest.mark.parametrize("change", ["agent", "revision", "expired", "forced", "filters"])
def test_reconciliation_and_variant_isolation(site, change, monkeypatch):
    source = Source()
    source.crawl(site)
    if change == "revision":
        monkeypatch.setattr(catalog, "REVISION", 123)
    elif change == "expired":
        CatalogCache.objects.update(reconciled_at=timezone.now() - timedelta(days=8))
    elif change == "filters":
        site.site_config = {"variant": "other"}
    source.pages[2] = source.pages[2].replace("USD90.000", "USD80.000")
    result = source.crawl(site, full=change == "forced", agent="other" if change == "agent" else "fixture")
    assert all(tag is None for _, tag in source.calls)
    assert result.price_changes


def test_private_pages_caps_and_robots(site, monkeypatch):
    source = Source()
    source.validators[1]["Cache-Control"] = "no-store"
    source.validators[2]["Vary"] = "Cookie"
    source.crawl(site)
    assert len(CatalogCache.objects.get(site=site).entries) == 1
    monkeypatch.setattr(conditional, "MAX_BYTES", 1)
    source.crawl(site)
    assert not CatalogCache.objects.exists()
    source.robots = "User-agent: *\nDisallow: /Venta"
    with pytest.raises(RobotsDisallowed):
        source.crawl(site)
    assert source.calls == [(0, None)]
