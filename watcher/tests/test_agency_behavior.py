"""How an agency usually behaves on price (Issue #235): from the event log, offline, with minimum samples."""
from datetime import timedelta

import pytest
from django.utils import timezone

from watcher.market.agency import MATURE_DAYS, MIN_CUT, MIN_LISTINGS, agency_behavior
from watcher.models import Listing, ListingEvent, Site

NOW = timezone.now()
Kind = ListingEvent.Kind


@pytest.fixture
def site(db):
    return Site.objects.create(name="S", base_url="https://s.test")


def _listing(site, agency, pid, age_days=60):
    return Listing.objects.create(site=site, publication_id=pid, canonical_url=f"https://s.test/{pid}",
                                  operation_type="sale", source_agency=agency,
                                  first_seen=NOW - timedelta(days=age_days), last_seen=NOW)


def _move(listing, days_after_first, old, new, currency="USD"):
    kind = Kind.PRICE_CUT if new < old else Kind.PRICE_RAISE
    ListingEvent.objects.create(listing=listing, at=listing.first_seen + timedelta(days=days_after_first), kind=kind,
                                field="price", old=str(old), new=str(new), currency=currency,
                                pct=round((new - old) / old * 100, 2))


def _agency(site, name, total, cut, *, days_to_first=(10, 20, 30), prefix="a"):
    out = []
    for i in range(total):
        listing = _listing(site, name, f"{prefix}{i}")
        if i < cut:
            _move(listing, days_to_first[i % len(days_to_first)], 100_000, 95_000)
        out.append(listing)
    return out


def test_an_agency_with_enough_listings_gets_its_share_and_medians(site):
    _agency(site, "Hakim", total=20, cut=10)
    [row] = agency_behavior(NOW)
    assert row == {"agency": "Hakim", "listings": 20, "cut_share": 0.5,
                   "first_cut_days_median": 20.0, "total_move_pct_median": -5.0}


def test_small_agencies_are_left_out_and_the_medians_need_enough_cut_listings(site):
    _agency(site, "Tiny", total=MIN_LISTINGS - 1, cut=MIN_LISTINGS - 1, prefix="t")
    _agency(site, "Steady", total=15, cut=MIN_CUT - 1, prefix="s")
    [row] = agency_behavior(NOW)
    assert row["agency"] == "Steady" and row["cut_share"] == round((MIN_CUT - 1) / 15, 3)
    assert row["first_cut_days_median"] is None and row["total_move_pct_median"] is None


def test_young_listings_do_not_count_yet(site):
    for i in range(12):
        _listing(site, "New", f"n{i}", age_days=MATURE_DAYS - 1)
    assert agency_behavior(NOW) == []


def test_a_raise_after_a_cut_and_several_cuts_use_the_first_and_last_price(site):
    listings = _agency(site, "Mixed", total=10, cut=0)
    for i, listing in enumerate(listings[:6]):
        _move(listing, 5, 100_000, 90_000)
        _move(listing, 15, 90_000, 80_000)
        if i % 2:
            _move(listing, 25, 80_000, 85_000)                   # raised again at the end: total is 100k -> 85k
    [row] = agency_behavior(NOW)
    assert row["cut_share"] == 0.6 and row["first_cut_days_median"] == 5.0
    assert row["total_move_pct_median"] == -17.5                 # three at -20%, three at -15%: median -17.5


def test_a_currency_switch_does_not_mix_into_the_total(site):
    listings = _agency(site, "Switch", total=10, cut=0)
    for listing in listings[:6]:
        _move(listing, 5, 100_000, 90_000)
        _move(listing, 10, 100_000_000, 120_000_000, currency="ARS")      # an ARS raise afterwards
    [row] = agency_behavior(NOW)
    assert row["total_move_pct_median"] == 20.0                  # the current (last) currency only


def test_listings_without_an_agency_are_ignored(site):
    for i in range(12):
        _listing(site, "", f"x{i}")
    assert agency_behavior(NOW) == []
