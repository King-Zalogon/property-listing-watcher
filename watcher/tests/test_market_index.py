"""The weekly market index (Issue #234) on synthetic panels whose answers are known in advance."""
from datetime import datetime, timedelta
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from watcher.market import index
from watcher.models import Listing, ListingStatus, MarketIndex, Observation, Operation, Platform, Property, Site

NOW = timezone.make_aware(datetime(2026, 10, 15, 12))          # a Thursday
END = index.week_ends(1, NOW)[0]                               # Monday 2026-10-12 00:00


def test_week_ends_are_mondays_at_midnight_oldest_first():
    ends = index.week_ends(3, NOW)
    assert [timezone.localtime(e).strftime("%a %Y-%m-%d %H:%M") for e in ends] == \
        ["Mon 2026-09-28 00:00", "Mon 2026-10-05 00:00", "Mon 2026-10-12 00:00"]


def test_kaplan_meier_censors_the_units_still_listed():
    # 4 sold at 10, 20, 30, 40 days; 6 still listed at 50 days: S(40)=0.6 -> no median yet.
    assert index.km_median([(10, True), (20, True), (30, True), (40, True)] + [(50, False)] * 6) is None
    # Had those 6 left at 50-60 days instead, the median would be 30: KM only moves on real exits.
    assert index.km_median([(d, True) for d in (10, 20, 30, 40, 50, 60)]) == 30.0
    assert index.km_median([(10, True), (20, False), (30, True), (40, True)]) == 30.0


@pytest.fixture
def site(db):
    return Site.objects.create(name="S", base_url="https://s.example", platform=Platform.TOKKO)


def _unit(site, pid, usd_m2, days_ago, *, hood="Villa Urquiza", kind="Departamento", gone_days_ago=None,
          prices=None, prop=None):
    first = NOW - timedelta(days=days_ago)
    li = Listing.objects.create(site=site, publication_id=pid, canonical_url=f"https://s.example/{pid}",
                                operation_type=Operation.SALE, property_type=kind, neighborhood=hood,
                                first_seen=first, property=prop,
                                last_seen=NOW - timedelta(days=gone_days_ago) if gone_days_ago is not None else NOW,
                                status=ListingStatus.DELISTED if gone_days_ago is not None else ListingStatus.ACTIVE)
    for i, price in enumerate(prices or [usd_m2 * 50]):
        Observation.objects.create(listing=li, native_price=Decimal(price), native_currency="USD",
                                   covered_m2=Decimal("50"), scraped_at=first + timedelta(hours=1 + i))
    return li


def _row(rows, barrio="Villa Urquiza", kind=""):
    return next(r for r in rows if r.barrio == barrio and r.kind == kind and r.week_end == END)


def test_a_known_panel(site):
    for i in range(10):                                        # 10 live units at 2000..2900 USD/m²
        _unit(site, f"a{i}", 2000 + 100 * i, days_ago=60)
    _unit(site, "cut", 1000, days_ago=40, prices=[60000, 55000])     # 11th live unit, cut once
    _unit(site, "gone", 3000, days_ago=30, gone_days_ago=5)          # left last week
    _unit(site, "new", 2500, days_ago=6, kind="PH")                   # entered last week
    rows = index.weekly(index.units(), [END])
    r = _row(rows)
    assert r.active == 12                                      # 10 + cut + new (gone left before the end)
    prices = sorted([2000 + 100 * i for i in range(10)] + [1100, 2500])
    assert r.usd_m2_median == pytest.approx((prices[5] + prices[6]) / 2)
    assert (r.new, r.removed) == (1, 1)
    assert r.cut_share == pytest.approx(1 / 12)
    ph = _row(rows, kind="ph")
    assert ph.active == 1 and ph.usd_m2_median is None         # under MIN_N: counts only


def test_one_flat_on_two_sites_is_one_unit(site):
    other = Site.objects.create(name="T", base_url="https://t.example", platform=Platform.TOKKO)
    prop = Property.objects.create()
    _unit(site, "x", 2000, days_ago=20, prop=prop)
    _unit(other, "y", 1800, days_ago=10, prop=prop)
    [u] = index.units()
    assert u.since == NOW - timedelta(days=20)
    rows = index.weekly([u], [END])
    assert _row(rows).active == 1


def test_out_of_scope_listings_are_left_out(site):
    _unit(site, "rent", 2000, days_ago=10)
    Listing.objects.filter(publication_id="rent").update(operation_type=Operation.RENT)
    _unit(site, "office", 2000, days_ago=10, kind="Oficina")
    _unit(site, "gba", 2000, days_ago=10, hood="Olivos, Vicente López")
    assert index.units() == []


def test_the_command_stores_the_weeks_idempotently(site):
    for i in range(10):
        _unit(site, f"a{i}", 2000 + 100 * i, days_ago=60)
    out = StringIO()
    call_command("market_index", "--weeks", "2", stdout=out)
    assert "Villa Urquiza" in out.getvalue()
    count = MarketIndex.objects.count()
    assert count >= 2
    call_command("market_index", "--weeks", "2", stdout=StringIO())
    assert MarketIndex.objects.count() == count


def test_cycle_rebuilds_the_index_daily_before_the_push(site, settings, monkeypatch):
    settings.WATCHER = {**settings.WATCHER, "MARKET_INDEX_EVERY_DAYS": 1, "REQUEST_DELAY_SECONDS": 0}
    monkeypatch.setattr("watcher.management.commands.cycle.call_command", lambda *a, **k: None)
    for i in range(10):
        _unit(site, f"a{i}", 2000 + 100 * i, days_ago=60)
    out = StringIO()
    call_command("cycle", "--no-cloud", stdout=out)
    assert "== market index" in out.getvalue() and MarketIndex.objects.exists()
    out = StringIO()
    call_command("cycle", "--no-cloud", stdout=out)
    assert "== market index" not in out.getvalue()          # rebuilt today: not again
    settings.WATCHER = {**settings.WATCHER, "MARKET_INDEX_EVERY_DAYS": 0}
    MarketIndex.objects.all().delete()
    assert not index.due()
