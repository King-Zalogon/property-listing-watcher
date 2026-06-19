"""Reserved status: distinct from delisted, both reversal directions, matching."""
from decimal import Decimal

import pytest

from watcher.models import ListingStatus, Platform, Site
from watcher.platforms.base import ParsedListing
from watcher.services.changes import apply_delisting
from watcher.services.ingest import _status_for, _upsert_listing
from watcher.services.matching import all_matches
from watcher.models import Currency, Observation, Operation, SearchCriteria


def _pl(availability, pid="1"):
    return ParsedListing(
        publication_id=pid, canonical_url="https://m/1", operation_type="sale",
        property_type="PH", neighborhood="Villa Urquiza", address_block="Aizpurua 3333",
        native_price=Decimal("60000"), native_currency="USD",
        covered_m2=None, total_m2=Decimal("60"), surface_kind="total", rooms=2,
        availability=availability,
    )


@pytest.fixture
def site(db):
    return Site.objects.create(name="Mandia", base_url="https://m", platform=Platform.PIXEL)


def test_status_mapping():
    assert _status_for("sold") == ListingStatus.DELISTED
    assert _status_for("reserved") == ListingStatus.RESERVED
    assert _status_for("available") == ListingStatus.ACTIVE


def test_reserved_is_not_delisted(site):
    listing, created, _ = _upsert_listing(site, _pl("reserved"))
    assert created is True
    assert listing.status == ListingStatus.RESERVED


def test_reserved_to_active_reopen(site):
    _upsert_listing(site, _pl("reserved"))
    listing, created, prev = _upsert_listing(site, _pl("available"))
    assert created is False
    assert prev == ListingStatus.RESERVED
    assert listing.status == ListingStatus.ACTIVE
    assert listing.consecutive_misses == 0


def test_active_to_reserved_and_sold_to_active(site):
    _upsert_listing(site, _pl("available"))
    listing, _, prev = _upsert_listing(site, _pl("reserved"))
    assert prev == ListingStatus.ACTIVE and listing.status == ListingStatus.RESERVED
    # sold then available -> back to active
    _upsert_listing(site, _pl("sold"))
    listing, _, prev = _upsert_listing(site, _pl("available"))
    assert prev == ListingStatus.DELISTED and listing.status == ListingStatus.ACTIVE


def test_reserved_listing_delisted_by_absence(site):
    listing, _, _ = _upsert_listing(site, _pl("reserved"))
    # absent for N runs -> delisted even though it was reserved, not active
    for _ in range(3):
        apply_delisting(site, seen_ids=set(), threshold=3)
    listing.refresh_from_db()
    assert listing.status == ListingStatus.DELISTED


def test_matching_includes_reserved_labeled(site):
    SearchCriteria.objects.create(
        name="v1", enabled=True, neighborhoods=["Villa Urquiza"],
        operation_type=Operation.SALE, price_currency=Currency.USD,
        price_min=45000, price_max=80000, m2_min=35,
    )
    listing, _, _ = _upsert_listing(site, _pl("reserved"))
    Observation.objects.create(
        listing=listing, native_price=Decimal("60000"), native_currency=Currency.USD,
        total_m2=Decimal("60"), surface_kind="total", rooms=2,
    )
    matches = all_matches()
    assert len(matches) == 1
    assert matches[0].status == ListingStatus.RESERVED
