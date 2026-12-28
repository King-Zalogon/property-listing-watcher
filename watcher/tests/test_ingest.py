"""End-to-end ingest with a fake client: create, observe, price change, delist gate."""
from datetime import date
from decimal import Decimal

import pytest

from watcher.fetch.fetcher import Fetcher
from watcher.models import Currency, Listing, ListingStatus, Observation, Operation, Platform, Site, SiteRun, WatchRun
from watcher.platforms.base import CrawlResult, ParsedListing
from watcher.services.currency import FxRate
from watcher.services.ingest import _create_observation, ingest_site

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
    assert report.attribute_coverage["total_m2"]["total"] == 40
    assert report.attribute_coverage["total_m2"]["present"] > 0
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


def test_timed_out_crawl_preserves_existing_listings_and_skips_all_writes(site, settings):
    existing = _listing(site, "already-known")
    settings.WATCHER = {**settings.WATCHER, "SITE_CRAWL_BUDGET_SECONDS": 0}
    fetcher = Fetcher("test", delay_seconds=0, max_retries=1)

    report = ingest_site(site, fx=None, fetcher=fetcher)

    existing.refresh_from_db()
    assert report.timed_out is True
    assert report.complete is False
    assert "delisting skipped" in report.note
    assert existing.status == ListingStatus.ACTIVE
    assert existing.consecutive_misses == 0
    assert Observation.objects.filter(listing=existing).count() == 0
    fetcher.close()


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


def test_suspect_half_catalog_is_ingested_without_delisting_missing_rows(site, settings):
    settings.WATCHER = dict(settings.WATCHER, DELIST_AFTER_MISSES=1)
    ingest_site(site, fx=None, client=FakeClient(_full_routes()))
    run = WatchRun.objects.create(status=WatchRun.Status.OK)
    SiteRun.objects.create(run=run, site=site, site_name=site.name, outcome=SiteRun.Outcome.OK, seen=40)
    routes = {
        f"{BASE_URL}/Venta": fixture("venta_page1.html"),
        f"{BASE_URL}/Venta?p=2": fixture("venta_end.html"),
    }

    report = ingest_site(site, fx=None, client=FakeClient(routes))

    assert report.quality_verdict == "suspect"
    assert report.delisted == []
    assert Listing.objects.filter(site=site, status=ListingStatus.DELISTED).count() == 0
    assert Listing.objects.filter(site=site, status=ListingStatus.ACTIVE).count() == 40


def test_failed_item_contract_preserves_the_last_published_catalog(site, monkeypatch):
    ingest_site(site, fx=None, client=FakeClient(_full_routes()))
    observations_before = Observation.objects.count()

    class BrokenAdapter:
        def crawl(self):
            return CrawlResult(
                listings=[_pl(f"broken-{i}", property_type="") for i in range(4)],
                complete=True,
                pages_fetched=1,
            )

    monkeypatch.setattr("watcher.services.ingest.build_adapter", lambda *_: BrokenAdapter())
    report = ingest_site(site, fx=None, client=object())

    assert report.quality_verdict == "failed" and report.anomaly
    assert Listing.objects.filter(site=site).count() == 40
    assert Observation.objects.count() == observations_before
    site.health.refresh_from_db()
    assert site.health.paused and site.health.parse_anomaly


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


# --- Prompt #10b: cost_per_m2 stored at ingest time --------------------------

def _pl(pid, **overrides):
    fields = dict(
        publication_id=pid, canonical_url=f"https://x/{pid}",
        operation_type=Operation.SALE, property_type="Departamento",
        neighborhood="Villa Urquiza", address_block="Giribone 2300",
        native_price=Decimal("65000"), native_currency=Currency.USD,
        covered_m2=None, total_m2=Decimal("48.87"), rooms=2,
    )
    fields.update(overrides)
    return ParsedListing(**fields)


def _listing(site, pid):
    return Listing.objects.create(
        site=site, publication_id=pid, canonical_url=f"https://x/{pid}",
        operation_type=Operation.SALE, property_type="Departamento",
        neighborhood="Villa Urquiza",
    )


def test_cost_per_m2_stored_for_usd_listing(site):
    listing = _listing(site, "u1")
    obs = _create_observation(listing, _pl("u1"), fx=None)
    # 65000 / 48.87 ~= 1330.06
    assert obs.cost_per_m2 == Decimal("1330.06")


def test_cost_per_m2_stored_for_ars_converted_listing(site):
    listing = _listing(site, "a1")
    pl = _pl("a1", native_price=Decimal("78000000"), native_currency=Currency.ARS)
    fx = FxRate(rate=Decimal("1200"), source="dolarapi/blue", as_of=date.today())
    obs = _create_observation(listing, pl, fx=fx)
    assert obs.converted is True
    # usd_equivalent = 78,000,000 / 1200 = 65000 -> same cost/m2 as the USD case
    assert obs.usd_equivalent == Decimal("65000.00")
    assert obs.cost_per_m2 == Decimal("1330.06")


def test_cost_per_m2_null_when_price_missing(site):
    listing = _listing(site, "n1")
    pl = _pl("n1", native_price=None)
    obs = _create_observation(listing, pl, fx=None)
    assert obs.cost_per_m2 is None


def test_cost_per_m2_null_when_m2_zero_no_zero_division(site):
    listing = _listing(site, "z1")
    pl = _pl("z1", total_m2=Decimal("0"))
    obs = _create_observation(listing, pl, fx=None)  # must not raise
    assert obs.cost_per_m2 is None


def test_structured_attributes_and_provenance_are_observation_facts(site):
    listing = _listing(site, "attrs1")
    pl = _pl(
        "attrs1", expensas_ars=Decimal("95000"), age_years=0, a_estrenar=True,
        garage=False, balcony=True, terrace=False, floor="3", disposition="rear",
        orientation="SE", apto_credito=True,
        amenities=["elevator", "sum"], bathrooms=2,
        main_photo_url="https://images.example.test/property.jpg",
        attribute_sources={"expensas_ars": "structured", "balcony": "description"},
    )

    observation = _create_observation(listing, pl, fx=None)

    assert observation.expensas_ars == Decimal("95000")
    assert observation.age_years == 0 and observation.a_estrenar is True
    assert observation.garage is False and observation.balcony is True
    assert observation.terrace is False and observation.apto_credito is True
    assert observation.floor == "3" and observation.disposition == "rear"
    assert observation.orientation == "SE" and observation.bathrooms == 2
    assert observation.amenities == ["elevator", "sum"]
    assert observation.attribute_sources == {
        "expensas_ars": "structured", "balcony": "description"
    }
    assert not hasattr(observation, "description")


@pytest.mark.parametrize(("old", "latest", "verdict"), [(80, 40, "ok"), (40, 80, "suspect")])
def test_catalog_drop_uses_latest_success_by_run_time(site, old, latest, verdict):
    from datetime import timedelta

    from django.utils import timezone

    now = timezone.now()

    def record(days, count, outcome=SiteRun.Outcome.OK):
        run = WatchRun.objects.create(started_at=now - timedelta(days=days), status=WatchRun.Status.PARTIAL)
        SiteRun.objects.create(run=run, site=site, site_name=site.name, outcome=outcome, seen=count)

    record(4, old)
    record(2, latest)
    record(3, old)  # Late history import must not become the baseline.
    record(1, old, SiteRun.Outcome.INCOMPLETE)
    report = ingest_site(site, fx=None, client=FakeClient(_full_routes()))
    assert report.seen == 40
    assert report.quality_verdict == verdict
    assert report.quality_metrics["catalog_drop_rate"] == (0.5 if latest == 80 else 0)


def test_missing_robots_file_alone_does_not_quarantine_a_small_catalog(site):
    import httpx

    def answer(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text=fixture("venta_end.html" if request.url.query else "venta_page1.html"))

    with Fetcher("test", delay_seconds=0, transport=httpx.MockTransport(answer)) as fetcher:
        report = ingest_site(site, fetcher=fetcher)
    assert report.complete and report.seen == 20 and report.quality_verdict == "ok"
    assert report.quality_metrics["requests_attempted"] == 3
    assert report.quality_metrics["raw_http_errors"] == report.quality_metrics["absent_robots"] == 1
    assert report.quality_metrics["http_errors"] == 0
