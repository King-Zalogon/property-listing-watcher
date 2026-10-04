"""Price-change diff (native amount) and delisting threshold logic."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from watcher.models import (
    Currency,
    Listing,
    ListingStatus,
    Observation,
    Operation,
    Platform,
    Site,
)
from watcher.services.changes import apply_delisting, detect_price_change


@pytest.fixture
def site(db):
    return Site.objects.create(name="t", base_url="https://x", platform=Platform.TOKKO)


def _listing(site, pid="1"):
    return Listing.objects.create(
        site=site, publication_id=pid, canonical_url="https://x/p/1",
        operation_type=Operation.SALE,
    )


def _obs(listing, price, when, currency=Currency.USD):
    return Observation.objects.create(
        listing=listing, native_price=Decimal(price), native_currency=currency,
        scraped_at=when,
    )


def test_price_change_down(site):
    listing = _listing(site)
    now = timezone.now()
    _obs(listing, "100000", now - timedelta(days=1))
    _obs(listing, "90000", now)
    change = detect_price_change(listing)
    assert change.direction == "down"
    assert change.delta == Decimal("-10000")
    assert round(change.pct, 1) == Decimal("-10.0")


def test_no_change_same_price(site):
    listing = _listing(site)
    now = timezone.now()
    _obs(listing, "100000", now - timedelta(days=1))
    _obs(listing, "100000", now)
    assert detect_price_change(listing) is None


def test_currency_switch_is_not_a_price_change(site):
    listing = _listing(site)
    now = timezone.now()
    _obs(listing, "100000", now - timedelta(days=1), currency=Currency.USD)
    _obs(listing, "100000", now, currency=Currency.ARS)
    assert detect_price_change(listing) is None


def test_single_observation_has_no_change(site):
    listing = _listing(site)
    _obs(listing, "100000", timezone.now())
    assert detect_price_change(listing) is None


def test_delisting_increments_then_delists(site):
    listing = _listing(site, "42")
    # Not seen this run; threshold 2.
    apply_delisting(site, seen_ids=set(), threshold=2)
    listing.refresh_from_db()
    assert listing.consecutive_misses == 1
    assert listing.status == ListingStatus.ACTIVE
    apply_delisting(site, seen_ids=set(), threshold=2)
    listing.refresh_from_db()
    assert listing.consecutive_misses == 2
    assert listing.status == ListingStatus.DELISTED


def test_delisting_resets_when_seen_again(site):
    listing = _listing(site, "42")
    apply_delisting(site, seen_ids=set(), threshold=3)
    listing.refresh_from_db()
    assert listing.consecutive_misses == 1
    apply_delisting(site, seen_ids={"42"}, threshold=3)
    listing.refresh_from_db()
    assert listing.consecutive_misses == 0
    assert listing.status == ListingStatus.ACTIVE
