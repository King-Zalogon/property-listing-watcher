"""End-to-end ingest with a fake client: create, observe, price change, delist gate."""
from decimal import Decimal

import pytest

from watcher.models import Listing, ListingStatus, Observation, Platform, Site
from watcher.services.ingest import ingest_site

from .conftest import BASE_URL, FakeClient, FakeResponse, fixture


@pytest.fixture
def site(db):
    return Site.objects.create(
        name="Hakim", base_url=BASE_URL, platform=Platform.TOKKO
    )


def _full_routes(page1=None):
    return {
        f"{BASE_URL}/Venta": page1 or fixture("venta_page1.html"),
        f"{BASE_URL}/Venta?p=2": fixture("venta_p2.html"),
        f"{BASE_URL}/Venta?p=3": fixture("venta_end.html"),
    }


def test_first_run_creates_listings_and_observations(site):
    report = ingest_site(site, fx=None, client=FakeClient(_full_routes()))
    assert report.complete is True
    assert report.seen == 40
    assert len(report.new_listings) == 40
    assert Listing.objects.filter(site=site).count() == 40
    assert Observation.objects.count() == 40


def test_second_identical_run_has_no_changes(site):
    ingest_site(site, fx=None, client=FakeClient(_full_routes()))
    report = ingest_site(site, fx=None, client=FakeClient(_full_routes()))
    assert report.new_listings == []
    assert report.price_changes == []
    assert Observation.objects.count() == 80  # history kept


def test_price_edit_is_detected(site):
    ingest_site(site, fx=None, client=FakeClient(_full_routes()))
    edited = fixture("venta_page1.html").replace("USD218.000", "USD150.000")
    report = ingest_site(site, fx=None, client=FakeClient(_full_routes(page1=edited)))
    assert len(report.price_changes) == 1
    change = report.price_changes[0]
    assert change.direction == "down"
    assert change.old_price == Decimal("218000")
    assert change.new_price == Decimal("150000")


def test_incomplete_run_does_not_delist(site):
    ingest_site(site, fx=None, client=FakeClient(_full_routes()))
    # p=2 errors -> only page1 seen, enumeration incomplete.
    routes = {
        f"{BASE_URL}/Venta": fixture("venta_page1.html"),
        f"{BASE_URL}/Venta?p=2": FakeResponse("", status_code=500),
    }
    report = ingest_site(site, fx=None, client=FakeClient(routes))
    assert report.complete is False
    # Nothing penalized despite 20 listings being "missing" this run.
    assert all(l.consecutive_misses == 0 for l in Listing.objects.all())
    assert Listing.objects.filter(status=ListingStatus.DELISTED).count() == 0


def test_removed_listings_delisted_when_complete(site, settings):
    settings.WATCHER = dict(settings.WATCHER, DELIST_AFTER_MISSES=1)
    ingest_site(site, fx=None, client=FakeClient(_full_routes()))  # 40 active
    assert Listing.objects.filter(status=ListingStatus.ACTIVE).count() == 40
    # Now only page1's 20 are present; p=2 immediately hits the end sentinel.
    routes = {
        f"{BASE_URL}/Venta": fixture("venta_page1.html"),
        f"{BASE_URL}/Venta?p=2": fixture("venta_end.html"),
    }
    report = ingest_site(site, fx=None, client=FakeClient(routes))
    assert report.complete is True
    assert len(report.delisted) == 20
    assert Listing.objects.filter(status=ListingStatus.DELISTED).count() == 20
    assert Listing.objects.filter(status=ListingStatus.ACTIVE).count() == 20


def test_breakage_pauses_site_and_writes_nothing(site):
    report = ingest_site(
        site, fx=None,
        client=FakeClient({f"{BASE_URL}/Venta": fixture("venta_broken.html")}),
    )
    assert report.anomaly is True
    assert Listing.objects.count() == 0
    assert Observation.objects.count() == 0
    site.health.refresh_from_db()
    assert site.health.paused is True
    assert site.health.parse_anomaly is True
