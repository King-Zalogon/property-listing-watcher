"""The listing event log and what it adds up to (Issue #244)."""
from datetime import timedelta
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from watcher.models import Listing, ListingEvent, ListingStatus, Observation, Platform, Site
from watcher.platforms.base import CrawlResult, ParsedListing
from watcher.services import lifecycle
from watcher.services.ingest import ingest_site

from .conftest import FakeClient

Kind = ListingEvent.Kind
NOW = timezone.now()


@pytest.fixture
def site(db):
    return Site.objects.create(name="S", base_url="https://s.test", platform=Platform.OTHER)


def _listing(site, pid="1", **kw):
    defaults = dict(canonical_url=f"{site.base_url}/p/{pid}", operation_type="sale", neighborhood="Núñez",
                    property_type="Departamento", first_seen=NOW - timedelta(days=40), last_seen=NOW)
    return Listing.objects.create(site=site, publication_id=pid, **{**defaults, **kw})


def _obs(listing, days_ago, price, currency="USD", **kw):
    return Observation.objects.create(listing=listing, scraped_at=NOW - timedelta(days=days_ago),
                                      native_price=Decimal(price), native_currency=currency, **kw)


def _kinds(listing):
    return [(e.kind, e.field) for e in listing.events.all()]


def test_rebuild_adds_what_the_observations_prove_and_is_idempotent(site):
    listing = _listing(site)
    _obs(listing, 30, "100000", covered_m2=Decimal("50"), rooms=2)
    _obs(listing, 20, "95000", covered_m2=Decimal("50"), rooms=2)
    _obs(listing, 10, "99000", covered_m2=Decimal("52"), rooms=2)
    assert lifecycle.rebuild_from_observations() == 4         # first seen, a cut, a raise, a surface change
    assert lifecycle.rebuild_from_observations() == 0         # nothing new the second time
    assert _kinds(listing) == [(Kind.FIRST_SEEN, ""), (Kind.PRICE_CUT, "price"), (Kind.PRICE_RAISE, "price"),
                               (Kind.ATTRIBUTE, "covered_m2")]
    cut = listing.events.get(kind=Kind.PRICE_CUT)
    assert (cut.old, cut.new, cut.currency, cut.pct) == ("100000", "95000", "USD", -5.0)
    call_command("rebuild_listing_events", stdout=StringIO())
    assert listing.events.count() == 4


def test_a_currency_switch_is_no_price_event(site):
    listing = _listing(site)
    _obs(listing, 20, "100000000", currency="ARS")
    _obs(listing, 10, "90000", currency="USD")
    lifecycle.rebuild_from_observations()
    assert _kinds(listing) == [(Kind.FIRST_SEEN, "")]


def test_lifecycle_facts_add_the_log_up(site):
    listing = _listing(site)
    ListingEvent.objects.bulk_create([
        ListingEvent(listing=listing, at=NOW - timedelta(days=40), kind=Kind.FIRST_SEEN),
        ListingEvent(listing=listing, at=NOW - timedelta(days=30), kind=Kind.PRICE_CUT, field="price",
                     old="100000", new="90000", currency="USD", pct=-10.0),
        ListingEvent(listing=listing, at=NOW - timedelta(days=20), kind=Kind.PRICE_CUT, field="price",
                     old="90000", new="81000", currency="USD", pct=-10.0),
        ListingEvent(listing=listing, at=NOW - timedelta(days=15), kind=Kind.STATUS, field="status",
                     old="active", new="reserved"),
        ListingEvent(listing=listing, at=NOW - timedelta(days=10), kind=Kind.STATUS, field="status",
                     old="reserved", new="active"),
        ListingEvent(listing=listing, at=NOW - timedelta(days=5), kind=Kind.STATUS, field="status",
                     old="active", new="delisted"),
        ListingEvent(listing=listing, at=NOW - timedelta(days=2), kind=Kind.STATUS, field="status",
                     old="delisted", new="active"),
        ListingEvent(listing=listing, at=NOW - timedelta(days=2), kind=Kind.RELISTED, field="status",
                     old="delisted", new="active"),
    ])
    facts = lifecycle.lifecycle_facts(listing, now=NOW)
    assert facts.days_up == 40 and facts.price_cuts == 2 and facts.price_raises == 0
    assert facts.total_cut_pct == -19.0 and facts.last_cut_at == NOW - timedelta(days=20)
    assert facts.relists == 1 and facts.reserved_days == 5
    assert lifecycle.lifecycle_facts(_listing(site, "2")) is None


def _parsed(pid, price, *, hood="Núñez", m2=Decimal("50"), availability="available"):
    return ParsedListing(
        publication_id=pid, canonical_url=f"https://s.test/p/{pid}", operation_type="sale", property_type="Departamento",
        neighborhood=hood, address_block="Monroe 5100", native_price=Decimal(price), native_currency="USD",
        covered_m2=m2, total_m2=None, rooms=2, availability=availability)


class _Adapter:
    listings = []
    complete = True

    def __init__(self, *a, **k):
        pass

    def crawl(self):
        return CrawlResult(listings=list(type(self).listings), complete=type(self).complete, pages_fetched=1)


def _run(site, monkeypatch, listings, complete=True):
    _Adapter.listings, _Adapter.complete = listings, complete
    monkeypatch.setattr("watcher.services.ingest.build_adapter", lambda site, client: _Adapter())
    return ingest_site(site, fx=None, client=FakeClient({}))


@pytest.mark.django_db
def test_ingest_writes_the_events_a_run_implies(site, monkeypatch, settings):
    settings.WATCHER = {**settings.WATCHER, "DELIST_AFTER_MISSES": 1}
    _run(site, monkeypatch, [_parsed("1", "100000")])
    listing = Listing.objects.get()
    assert _kinds(listing) == [(Kind.FIRST_SEEN, "")]

    _run(site, monkeypatch, [_parsed("1", "90000", hood="Belgrano", m2=Decimal("55"), availability="reserved")])
    kinds = _kinds(listing)
    assert (Kind.PRICE_CUT, "price") in kinds and (Kind.STATUS, "status") in kinds
    assert (Kind.ATTRIBUTE, "neighborhood") in kinds and (Kind.ATTRIBUTE, "covered_m2") in kinds
    assert listing.events.get(kind=Kind.PRICE_CUT).pct == -10.0

    _run(site, monkeypatch, [_parsed("9", "50000")])           # listing 1 is absent on a complete crawl
    listing.refresh_from_db()
    assert listing.status == ListingStatus.DELISTED
    assert listing.events.filter(kind=Kind.STATUS, new="delisted").exists()

    _run(site, monkeypatch, [_parsed("1", "90000"), _parsed("9", "50000")])    # and it comes back
    assert listing.events.filter(kind=Kind.RELISTED).count() == 1
    facts = lifecycle.lifecycle_facts(listing)
    assert facts.price_cuts == 1 and facts.relists == 1 and facts.total_cut_pct == -10.0


@pytest.mark.django_db
def test_an_unchanged_rescrape_adds_no_event(site, monkeypatch):
    _run(site, monkeypatch, [_parsed("1", "100000")])
    _run(site, monkeypatch, [_parsed("1", "100000")])
    assert Listing.objects.get().events.count() == 1


@pytest.mark.django_db
def test_the_rebuild_after_live_ingest_adds_nothing(site, monkeypatch):
    _run(site, monkeypatch, [_parsed("1", "100000")])
    _run(site, monkeypatch, [_parsed("1", "90000", m2=Decimal("55"))])
    assert lifecycle.rebuild_from_observations() == 0           # live and rebuilt events are the same rows

