"""Sites enumerated from their sitemap, a bounded number of unit pages per run (interwin, Issue #72)."""
import json
from datetime import timedelta
from decimal import Decimal

import httpx
import pytest
from django.utils import timezone

from watcher.fetch.fetcher import CrawlBudgetExceeded
from watcher.models import CatalogRecord, Listing, ListingStatus, Platform, Site, SiteConfig
from watcher.platforms import sitemap
from watcher.platforms.generic import GenericConfigAdapter, flight_records
from watcher.platforms.site_specs import spec_for_host
from watcher.services.ingest import ingest_site
from watcher.services.site_quality import assess

from .conftest import FakeResponse, fixture

BASE = "https://www.interwin.com.ar"
SITEMAP = f"{BASE}/sitemap.xml"


def unit(pid, **record):
    """A unit's page as the site serves it: its record inside the Next.js flight data."""
    data = {"id": int(pid), "operationType": "Venta", "postingType": "Propiedad", "realEstateType": "Departamento",
            "saleAmountUSD": 100000, "address": f"Sinclair {pid}", "totalArea": 50, "rooms": "2",
            "fullLocation": "| Argentina | Capital Federal | Palermo |", **record}
    text = f'9:["$","$L1",null,{{"property":{json.dumps(data)}}}]'
    return f"<html><body><script>self.__next_f.push([1,{json.dumps(text)}])</script></body></html>"


def listing_of(pids):
    return "<urlset>" + "".join(f"<url><loc>{BASE}/propiedades/{p}</loc></url>" for p in pids) + "</urlset>"


class Client:
    """Answers from ``pages`` ({id: body | status | exception}); anything else is a 404."""

    def __init__(self, pids, pages=None, sitemap_body=None):
        self.sitemap = listing_of(pids) if sitemap_body is None else sitemap_body
        self.pages = {str(p): unit(p) for p in pids} | {str(k): v for k, v in (pages or {}).items()}
        self.read = []

    def get(self, url):
        if url == SITEMAP:
            return self.sitemap if isinstance(self.sitemap, FakeResponse) else FakeResponse(self.sitemap)
        pid = url.rsplit("/", 1)[1]
        self.read.append(pid)
        answer = self.pages.get(pid, 404)
        if isinstance(answer, Exception):
            raise answer
        return FakeResponse("", status_code=answer) if isinstance(answer, int) else FakeResponse(answer)


@pytest.fixture
def site(db):
    site = Site.objects.create(name="interwin", base_url=BASE, platform=Platform.OTHER)
    SiteConfig.objects.create(site=site, spec=spec_for_host("interwin.com.ar"))
    return site


def run(site, client):
    return ingest_site(site, client=client)


def active(site):
    return set(site.listings.filter(status=ListingStatus.ACTIVE).values_list("publication_id", flat=True))


def later(**delta):
    CatalogRecord.objects.update(checked_at=timezone.now() - timedelta(**delta))


# --- parsing the real pages -------------------------------------------------------------------------------

def test_a_unit_page_gives_every_fact(db):
    adapter = GenericConfigAdapter(Site(base_url=BASE, platform=Platform.OTHER), None,
                                   spec=spec_for_host("interwin.com.ar"))
    flat, = adapter.parse_cards(fixture("interwin_unit_flat.html"))
    assert (flat.publication_id, flat.canonical_url) == ("2686447", f"{BASE}/propiedades/2686447")
    assert (flat.operation_type, flat.property_type, flat.neighborhood) == ("sale", "Departamento", "Palermo")
    assert flat.address_block == "Sinclair al 3200"
    assert (flat.native_price, flat.native_currency) == (Decimal("108000"), "USD")
    assert (flat.covered_m2, flat.total_m2, flat.surface_kind) == (Decimal("31"), Decimal("34"), "covered")
    assert (flat.rooms, flat.bathrooms, flat.garage, flat.age_years) == (1, 1, False, 41)
    assert (flat.expensas_ars, flat.disposition, flat.orientation) == (Decimal("202000"), "rear", "SE")
    assert flat.main_photo_url.startswith("https://static.tokkobroker.com/w_pics/")
    office, = adapter.parse_cards(fixture("interwin_unit_office.html"))
    assert (office.property_type, office.garage, office.bathrooms) == ("Oficina", True, 7)


def test_the_sitemap_gives_units_only():
    assert set(sitemap.unit_urls(fixture("interwin_sitemap.xml"), BASE, r"^/propiedades/(\d+)/?$")) == {
        "2686447", "292215", "292837", "1828790"}
    assert sitemap.unit_urls("<urlset><url><loc>https://other.example/propiedades/1</loc></url></urlset>",
                             BASE, r"^/propiedades/(\d+)/?$") == {}


@pytest.mark.parametrize("record, expected", [
    ({"operationType": "Alquiler"}, 0), ({"operationType": "Venta | Alquiler"}, 1),
    ({"postingType": "Emprendimiento"}, 0),
])
def test_only_units_for_sale(record, expected):
    adapter = GenericConfigAdapter(Site(base_url=BASE), None, spec=spec_for_host("interwin.com.ar"))
    assert len(adapter.parse_cards(unit(1, **record))) == expected


@pytest.mark.parametrize("record, field, expected", [
    ({"saleAmountUSD": None}, "native_currency", ""), ({"saleAmountUSD": 451508.5}, "native_price", Decimal("451508.5")),
    ({"totalArea": 45.125}, "total_m2", Decimal("45.125")), ({"totalArea": 0}, "total_m2", None),
    ({"antiquity": -1}, "age_years", None),
    ({"fullLocation": "| Argentina | Capital Federal | Centro (Capital Federal) | Microcentro |"}, "neighborhood",
     "San Nicolás"),
    ({"fullLocation": "| Argentina | G.B.A. Zona Norte | Escobar | Garin |"}, "neighborhood", "Garin"),
    ({"fullLocation": None}, "neighborhood", ""),
])
def test_json_values_are_read_as_numbers_and_places(record, field, expected):
    adapter = GenericConfigAdapter(Site(base_url=BASE), None, spec=spec_for_host("interwin.com.ar"))
    listing, = adapter.parse_cards(unit(1, **record))
    assert getattr(listing, field) == expected


def test_flight_data_that_cannot_be_decoded_is_no_record():
    assert flight_records("", "property") == flight_records('<script>self.__next_f.push([1,"\\x"])</script>', "p") == []
    assert flight_records('<script>self.__next_f.push([1,"\\"property\\":{\\"id\\":"])</script>', "property") == []


# --- several runs -----------------------------------------------------------------------------------------

def test_a_big_catalog_fills_over_runs_and_delists_nothing(site, monkeypatch):
    monkeypatch.setattr(sitemap, "MAX_PER_RUN", 4)
    pids = [str(p) for p in range(1, 11)]
    for expected in (4, 8, 10):
        client = Client(pids)
        report = run(site, client)
        assert report.complete and len(client.read) <= 4 and report.delisted == []
        assert len(active(site)) == expected
    client = Client(pids)
    assert run(site, client).seen == 10 and client.read == []          # all read today: only the sitemap
    assert not Listing.objects.filter(consecutive_misses__gt=0).exists()


def test_the_longest_unread_unit_is_read_again_and_a_new_price_is_noticed(site, monkeypatch):
    run(site, Client(["1", "2"]))
    later(days=2)
    CatalogRecord.objects.filter(publication_id="2").update(checked_at=timezone.now() - timedelta(days=5))
    monkeypatch.setattr(sitemap, "MAX_PER_RUN", 2)
    client = Client(["1", "2", "3"], {"2": unit(2, saleAmountUSD=90000)})
    report = run(site, client)
    assert client.read == ["3", "2"]                                   # new first, then the oldest
    assert [c.new_price for c in report.price_changes] == [Decimal("90000")]


def test_a_rental_is_remembered_and_not_asked_for_every_day(site):
    pages = {"3": unit(3, operationType="Alquiler")}
    run(site, Client(["1", "2", "3"], pages))
    assert active(site) == {"1", "2"} and CatalogRecord.objects.get(publication_id="3").row is None
    later(days=2)
    client = Client(["1", "2", "3"], pages)
    assert run(site, client).complete and client.read == ["1", "2"]


def test_a_unit_that_leaves_the_sitemap_or_answers_404_is_missed_then_delisted(site, settings):
    settings.WATCHER = {**settings.WATCHER, "DELIST_AFTER_MISSES": 2}
    run(site, Client(range(1, 9)))
    later(days=2)
    run(site, Client([p for p in range(1, 9) if p != 2], {"1": 404}))
    assert {"1", "2"} <= active(site)                                  # one miss is not enough
    run(site, Client([p for p in range(1, 9) if p != 2], {"1": 404}))
    assert active(site) == {str(p) for p in range(3, 9)}
    assert not CatalogRecord.objects.filter(publication_id="2").exists()


def test_a_page_that_fails_keeps_what_was_known(site):
    run(site, Client(["1", "2", "3"]))
    later(days=2)
    report = run(site, Client(["1", "2", "3"], {"1": 500, "2": httpx.ConnectError("x")}))
    assert report.complete and report.seen == 3 and active(site) == {"1", "2", "3"}


def test_a_stored_listing_that_could_not_be_read_makes_the_run_incomplete(site):
    run(site, Client(["1", "2", "3"]))
    CatalogRecord.objects.all().delete()
    report = run(site, Client(["1", "2", "3"], {"1": 503}))
    assert not report.complete and "nothing is delisted" in report.note
    assert not Listing.objects.filter(consecutive_misses__gt=0).exists()


def test_a_site_that_refuses_us_is_left_alone(site):
    run(site, Client(range(1, 4)))
    later(days=2)
    client = Client(range(1, 20), dict.fromkeys(range(1, 20), 403))
    report = run(site, client)
    assert len(client.read) == sitemap.MAX_FAILURES and not report.anomaly and "stopped" in report.note
    assert active(site) == {"1", "2", "3"}


def test_pages_without_a_record_are_a_breakage_that_writes_nothing(site):
    run(site, Client(range(1, 8)))
    later(days=2)
    report = run(site, Client(range(1, 8), dict.fromkeys(range(1, 8), "<html><body>new design</body></html>")))
    assert report.anomaly and len(active(site)) == 7
    site.health.refresh_from_db()
    assert site.health.paused


@pytest.mark.parametrize("body, anomaly", [
    (FakeResponse("", status_code=503), False), ("<urlset><url><loc>https://www.interwin.com.ar/prop", False),
    ("<urlset></urlset>", True),
])
def test_a_bad_sitemap_never_delists(site, body, anomaly):
    run(site, Client(["1", "2", "3"]))
    report = run(site, Client([], sitemap_body=body))
    assert not report.complete and report.anomaly is anomaly and active(site) == {"1", "2", "3"}


def test_an_interrupted_run_keeps_what_it_read(site):
    report = run(site, Client(["1", "2", "3", "4"], {"3": CrawlBudgetExceeded("x")}))
    assert report.seen == 2 and "time budget reached" in report.note
    client = Client(["1", "2", "3", "4"])
    run(site, client)
    assert client.read == ["3", "4"] and len(active(site)) == 4


def test_a_changed_spec_reads_again_without_losing_listings(site, monkeypatch):
    run(site, Client(["1", "2", "3"]))
    CatalogRecord.objects.update(version="older")
    monkeypatch.setattr(sitemap, "MAX_PER_RUN", 1)
    client = Client(["1", "2", "3"])
    assert run(site, client).seen == 3 and len(client.read) == 1


def test_a_dry_run_reads_a_sample_and_stores_nothing(db):
    client = Client(range(1, 40))
    result = GenericConfigAdapter(Site(name="x", base_url=BASE, platform=Platform.OTHER), client,
                                  spec=spec_for_host("interwin.com.ar")).crawl()
    assert result.complete and len(client.read) == sitemap.DRY_RUN and assess(result.listings, BASE).ok
    assert not CatalogRecord.objects.exists()


def test_replaying_or_checking_a_stored_site_touches_no_record(site):
    run(site, Client(["1", "2"]))
    before = list(CatalogRecord.objects.values_list("publication_id", "status", "checked_at"))
    GenericConfigAdapter(site, Client(["1", "2"], {"1": 404, "2": 404})).crawl()      # an offline replay's gaps
    assert list(CatalogRecord.objects.values_list("publication_id", "status", "checked_at")) == before


def test_no_description_or_producer_is_kept(site):
    run(site, Client(["1"], {"1": unit(1, description="Hermoso piso", characteristics="Productor: Ana - a@b.c, SUM")}))
    stored = json.dumps(list(CatalogRecord.objects.values_list("row", flat=True)))
    assert '"sum"' in stored and "Hermoso" not in stored and "a@b.c" not in stored
