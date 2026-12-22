from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.utils import timezone

from watcher.fetch.fetcher import CrawlBudgetExceeded
from watcher.models import CatalogCommit, CatalogStage, Observation, Platform, Site, WatchRun
from watcher.platforms import catalog
from watcher.services import ingest

from .conftest import BASE_URL, FakeClient, fixture

pytestmark = pytest.mark.django_db
URL = BASE_URL + "/Venta"
SECOND = URL + "?p=2"
THIRD = URL + "?p=3"
END = URL + "?p=4"


def routes():
    return {URL: fixture("venta_page1.html"), SECOND: fixture("venta_p2.html"),
            THIRD: fixture("venta_p2.html"), END: fixture("venta_end.html")}


@pytest.fixture
def site():
    return Site.objects.create(name="Example", base_url=BASE_URL, platform=Platform.TOKKO)


class Interrupt(FakeClient):
    def get(self, url):
        if url == END:
            raise CrawlBudgetExceeded("interrupted")
        return super().get(url)


def interrupt(site):
    assert ingest.ingest_site(site, client=Interrupt(routes())).timed_out
    assert CatalogStage.objects.filter(site=site).count() == 3


def test_resume_matches_full_even_with_overlapping_pages(site):
    interrupt(site)
    assert not site.listings.exists()
    client = FakeClient(routes())
    report = ingest.ingest_site(site, client=client)
    assert report.complete and report.seen == 40
    assert client.calls == [URL, THIRD, END]
    assert not CatalogStage.objects.exists()
    full = Site.objects.create(name="Full", base_url=BASE_URL, platform=Platform.TOKKO)
    ingest.ingest_site(full, client=FakeClient(routes()))

    def observed(source):
        return list(Observation.objects.filter(listing__site=source).order_by("listing__publication_id")
                    .values_list("listing__publication_id", "native_price", "native_currency"))
    assert observed(site) == observed(full)


@pytest.mark.parametrize("reason", ["expired", "version", "filter", "corrupt", "reorder"])
def test_invalid_prefix_restarts(site, reason, monkeypatch):
    interrupt(site)
    pages = routes()
    if reason == "expired":
        CatalogStage.objects.update(started_at=timezone.now() - timedelta(days=2))
    elif reason == "version":
        monkeypatch.setattr(catalog, "REVISION", 101)
    elif reason == "filter":
        site.site_config = {"filter": "changed"}
    elif reason == "corrupt":
        CatalogStage.objects.filter(position=1).update(page={})
    else:
        pages[URL], pages[THIRD] = pages[THIRD], pages[URL]
    client = FakeClient(pages)
    assert ingest.ingest_site(site, client=client).seen == 40
    assert SECOND in client.calls and not CatalogStage.objects.exists()


def test_verify_interior_before_absence(site):
    ingest.ingest_site(site, client=FakeClient(routes()))
    changed = routes()
    changed[SECOND] = changed[THIRD] = changed[URL]
    assert ingest.ingest_site(site, client=Interrupt(changed)).timed_out
    changed[SECOND] = routes()[SECOND]
    client = FakeClient(changed)
    assert ingest.ingest_site(site, client=client).seen == 40
    assert SECOND in client.calls
    assert not site.listings.filter(consecutive_misses__gt=0).exists()


def test_commit_and_receipt_are_atomic(site, monkeypatch):
    fetcher = SimpleNamespace(watch_run_id=WatchRun.objects.create().pk)
    with monkeypatch.context() as patch:
        def fail(*args, **kwargs):
            raise RuntimeError("crash")
        patch.setattr(ingest, "apply_delisting", fail)
        with pytest.raises(RuntimeError, match="crash"):
            ingest.ingest_site(site, fetcher=fetcher, client=FakeClient(routes()))
    assert not Observation.objects.exists() and not CatalogCommit.objects.exists()
    assert CatalogStage.objects.count() == 3
    assert ingest.ingest_site(site, fetcher=fetcher, client=FakeClient(routes())).seen == 40
    retry = FakeClient({})
    assert ingest.ingest_site(site, fetcher=fetcher, client=retry).seen == 40
    assert not retry.calls and Observation.objects.count() == 40


def test_size_cap_falls_back_to_live_walk(site, monkeypatch):
    monkeypatch.setattr(catalog, "MAX_BYTES", 1)
    assert ingest.ingest_site(site, client=Interrupt(routes())).timed_out
    assert not CatalogStage.objects.exists()
