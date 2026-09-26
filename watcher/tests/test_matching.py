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


def test_cost_per_m2_lowest_first_nulls_last(site, criteria):
    # criteria has no m2_max/rooms constraints beyond the fixture's, so a
    # listing with total_m2=None still matches (m2_min check only applies to
    # match_m2 when set) -- exercising the "null cost/m2 sorts last" rule.
    cheaper = _listing(site, pid="cheap")   # USD 46000 / 46 m2 ~= 1000/m2
    Observation.objects.create(
        listing=cheaper, native_price=Decimal("46000"),
        native_currency=Currency.USD, total_m2=Decimal("46"),
    )
    pricier = _listing(site, pid="pricier")  # USD 80000 / 40 m2 = 2000/m2
    Observation.objects.create(
        listing=pricier, native_price=Decimal("80000"),
        native_currency=Currency.USD, total_m2=Decimal("40"),
    )
    no_m2 = _listing(site, pid="no-m2")  # matches (m2_min only enforced if set)
    Observation.objects.create(
        listing=no_m2, native_price=Decimal("50000"), native_currency=Currency.USD,
    )
    criteria.m2_min = None  # let the null-m2 listing through to test the sort

    matches = matches_for(criteria)
    ids = [m.listing.publication_id for m in matches]
    assert ids == ["cheap", "pricier", "no-m2"]
    assert matches[0].cost_per_m2 == Decimal("1000.00")
    assert matches[1].cost_per_m2 == Decimal("2000.00")
    assert matches[2].cost_per_m2 is None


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


@pytest.mark.django_db
def test_all_matches_query_count_is_constant(django_assert_max_num_queries):
    """Matches must not issue per-listing queries, nor load full history."""
    from datetime import timedelta

    from django.utils import timezone

    from watcher.models import Listing, Observation, Platform, SearchCriteria, Site
    from watcher.services.matching import all_matches

    site = Site.objects.create(name="S", base_url="https://s", platform=Platform.TOKKO)
    for crit in ("a", "b"):
        SearchCriteria.objects.create(name=crit, neighborhoods=["Villa Urquiza"], operation_type="sale")
    now = timezone.now()
    for i in range(30):
        listing = Listing.objects.create(site=site, publication_id=str(i), canonical_url=f"https://s/{i}",
                                         operation_type="sale", neighborhood="Villa Urquiza")
        for d in range(5):
            Observation.objects.create(listing=listing, native_price=Decimal(60000 + d), native_currency="USD",
                                       total_m2=Decimal("50"), scraped_at=now - timedelta(days=d))
    with django_assert_max_num_queries(4):
        matches = all_matches()
    assert len(matches) == 30
    assert all(m.searches == ["a", "b"] for m in matches)
    assert all(m.price_change is not None and not m.is_new for m in matches)


@pytest.mark.django_db
def test_area_median_compares_cost_per_m2_within_neighborhood():
    from watcher.models import Listing, Observation, Platform, SearchCriteria, Site
    from watcher.services.matching import AREA_MIN_SAMPLE, all_matches

    site = Site.objects.create(name="S", base_url="https://s", platform=Platform.TOKKO)
    SearchCriteria.objects.create(name="vu", neighborhoods=["Villa Urquiza"], operation_type="sale",
                                  price_max=Decimal("70000"))
    # USD/m² 1000, 1100, 1200, 1300, 1400 (median 1200); the search only matches the cheap ones,
    # but the median is over every active listing in the area.
    for i, price in enumerate((50000, 55000, 60000, 65000, 70000)):
        listing = Listing.objects.create(site=site, publication_id=str(i), canonical_url=f"https://s/{i}",
                                         operation_type="sale", neighborhood="Villa Urquiza")
        Observation.objects.create(listing=listing, native_price=Decimal(price), native_currency="USD",
                                   covered_m2=Decimal("50"), surface_kind="covered")
    by_price = {m.usd_price: m for m in all_matches()}
    cheapest = by_price[Decimal("50000")]
    assert cheapest.area.median == Decimal("1200")
    assert cheapest.area.count == AREA_MIN_SAMPLE
    assert round(cheapest.vs_area_pct, 1) == -16.7


@pytest.mark.django_db
def test_area_median_needs_minimum_sample():
    from watcher.models import Listing, Observation, Platform, SearchCriteria, Site
    from watcher.services.matching import all_matches

    site = Site.objects.create(name="S", base_url="https://s", platform=Platform.TOKKO)
    SearchCriteria.objects.create(name="all", operation_type="sale")
    for i in range(3):
        listing = Listing.objects.create(site=site, publication_id=str(i), canonical_url=f"https://s/{i}",
                                         operation_type="sale", neighborhood="Coghlan")
        Observation.objects.create(listing=listing, native_price=Decimal(60000), native_currency="USD",
                                   covered_m2=Decimal("50"), surface_kind="covered")
    assert all(m.vs_area_pct is None for m in all_matches())
