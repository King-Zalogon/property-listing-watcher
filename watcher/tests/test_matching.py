"""Criteria filtering: 45k floor, m2 floor, and ARS convert-and-flag."""
from datetime import date
from decimal import Decimal

import pytest

from watcher.models import (
    Currency,
    Listing,
    Observation,
    Operation,
    Platform,
    SearchCriteria,
    Site,
)
from watcher.services.matching import matches_for


@pytest.fixture
def site(db):
    return Site.objects.create(name="t", base_url="https://x", platform=Platform.TOKKO)


@pytest.fixture
def criteria():
    return SearchCriteria(
        name="vu",
        neighborhoods=["Villa Urquiza"],
        operation_type=Operation.SALE,
        price_currency=Currency.USD,
        price_min=Decimal("45000"),
        price_max=Decimal("80000"),
        m2_min=Decimal("35"),
    )


def _listing(site, *, neighborhood="Villa Urquiza", pid="1"):
    return Listing.objects.create(
        site=site, publication_id=pid, canonical_url="https://x/p/1",
        operation_type=Operation.SALE, property_type="Departamento",
        neighborhood=neighborhood,
    )


def test_in_range_usd_matches(site, criteria):
    listing = _listing(site)
    Observation.objects.create(
        listing=listing, native_price=Decimal("60000"),
        native_currency=Currency.USD, total_m2=Decimal("47"),
    )
    matches = matches_for(criteria)
    assert [m.listing.id for m in matches] == [listing.id]
    assert matches[0].converted is False


def test_below_45k_floor_excluded(site, criteria):
    listing = _listing(site, pid="2")
    Observation.objects.create(
        listing=listing, native_price=Decimal("40000"),
        native_currency=Currency.USD, total_m2=Decimal("47"),
    )
    assert matches_for(criteria) == []


def test_above_max_excluded(site, criteria):
    listing = _listing(site, pid="3")
    Observation.objects.create(
        listing=listing, native_price=Decimal("95000"),
        native_currency=Currency.USD, total_m2=Decimal("47"),
    )
    assert matches_for(criteria) == []


def test_below_m2_floor_excluded(site, criteria):
    listing = _listing(site, pid="4")
    Observation.objects.create(
        listing=listing, native_price=Decimal("60000"),
        native_currency=Currency.USD, total_m2=Decimal("30"),
    )
    assert matches_for(criteria) == []


def test_wrong_neighborhood_excluded(site, criteria):
    listing = _listing(site, neighborhood="Villa Devoto", pid="5")
    Observation.objects.create(
        listing=listing, native_price=Decimal("60000"),
        native_currency=Currency.USD, total_m2=Decimal("47"),
    )
    assert matches_for(criteria) == []


def test_ars_converted_value_matches_and_is_flagged(site, criteria):
    listing = _listing(site, pid="6")
    # Native ARS, converted to USD 60k -> within range; flagged approximate.
    Observation.objects.create(
        listing=listing, native_price=Decimal("72000000"),
        native_currency=Currency.ARS, total_m2=Decimal("47"),
        usd_equivalent=Decimal("60000"), fx_rate=Decimal("1200"),
        fx_rate_source="dolarapi/blue", fx_rate_date=date.today(), converted=True,
    )
    matches = matches_for(criteria)
    assert [m.listing.id for m in matches] == [listing.id]
    assert matches[0].converted is True
    assert matches[0].usd_price == Decimal("60000")
