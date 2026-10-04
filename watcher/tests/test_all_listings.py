"""The "All listings" page (Issue #137): every active listing, with a no-neighborhood filter."""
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
    SearchCriteria,
    Site,
)
from watcher.services import all_listings

pytestmark = pytest.mark.django_db


def _listing(site, pub, hood, price="60000", m2="50", street="Calle", status=ListingStatus.ACTIVE):
    listing = Listing.objects.create(
        site=site, publication_id=pub, canonical_url=f"https://{site.name}/p/{pub}",
        operation_type=Operation.SALE, property_type="Departamento", neighborhood=hood,
        address_block=f"{street} {pub}", first_seen=timezone.now(), status=status)
    Observation.objects.create(listing=listing, native_price=Decimal(price), native_currency="USD",
                               covered_m2=Decimal(m2), surface_kind="covered", rooms=2)
    return listing


@pytest.fixture
def world():
    hakim = Site.objects.create(name="hakim", base_url="https://hakim", platform=Platform.TOKKO)
    antar = Site.objects.create(name="antar", base_url="https://antar", platform=Platform.OTHER)
    SearchCriteria.objects.create(name="vu", neighborhoods=["Villa Urquiza"], operation_type=Operation.SALE,
                                  price_currency=Currency.USD, price_min=Decimal("45000"),
                                  price_max=Decimal("80000"), m2_min=Decimal("35"))
    return {
        "match": _listing(hakim, "1", "Villa Urquiza", street="Monroe"),
        "other": _listing(hakim, "2", "Belgrano", street="Cabildo"),
        "blank": _listing(antar, "3", "", price="70000", street="Bulnes"),
        "spaces": _listing(antar, "4", "   ", price="90000", street="Lima"),
        "gone": _listing(antar, "5", "", status=ListingStatus.DELISTED),
    }


def _addresses(resp):
    return [r.listing.address_block for r in resp.context["rows"]]


def test_requires_login(client, db):
    resp = client.get("/all/")
    assert resp.status_code == 302 and resp.url.startswith("/admin/login/")


def test_lists_active_listings_with_or_without_a_match(admin_client, world):
    resp = admin_client.get("/all/")
    assert resp.status_code == 200
    assert resp.context["total"] == 4  # the delisted one is not shown
    assert {r.listing.pk: r.is_match for r in resp.context["rows"]} == {
        world["match"].pk: True, world["other"].pk: False, world["blank"].pk: False, world["spaces"].pk: False}


def test_no_neighborhood_filter_includes_blank_and_whitespace(admin_client, world):
    resp = admin_client.get("/all/", {"hood": all_listings.NO_NEIGHBORHOOD})
    assert sorted(_addresses(resp)) == ["Bulnes 3", "Lima 4"]
    assert resp.context["no_hood_count"] == 2
    assert b"(no neighborhood) \xc2\xb7 2" in resp.content


def test_neighborhood_filter_is_case_insensitive(admin_client, world):
    resp = admin_client.get("/all/", {"hood": "belgrano"})
    assert _addresses(resp) == ["Cabildo 2"]


def test_site_and_match_filters(admin_client, world):
    antar = world["blank"].site
    resp = admin_client.get("/all/", {"site": antar.pk})
    assert sorted(_addresses(resp)) == ["Bulnes 3", "Lima 4"]
    resp = admin_client.get("/all/", {"match": "yes"})
    assert _addresses(resp) == ["Monroe 1"]
    resp = admin_client.get("/all/", {"match": "no", "site": world["other"].site.pk})
    assert _addresses(resp) == ["Cabildo 2"]


def test_sort_puts_missing_values_last_in_both_directions(admin_client, world):
    Observation.objects.filter(listing=world["blank"]).update(covered_m2=None)
    asc = admin_client.get("/all/", {"sort": "cost_m2", "dir": "asc"})
    desc = admin_client.get("/all/", {"sort": "cost_m2", "dir": "desc"})
    assert _addresses(asc)[-1] == "Bulnes 3" and _addresses(desc)[-1] == "Bulnes 3"
    assert _addresses(asc)[0] != _addresses(desc)[0]


def test_unknown_params_fall_back_to_defaults(admin_client, world):
    resp = admin_client.get("/all/", {"sort": "bogus", "dir": "sideways", "site": "x", "match": "?", "page": "zzz"})
    assert resp.status_code == 200 and len(resp.context["rows"]) == 4


def test_pagination(admin_client, world, monkeypatch):
    monkeypatch.setattr(all_listings, "PAGE_SIZE", 3)
    first = admin_client.get("/all/")
    assert len(first.context["rows"]) == 3 and first.context["next_url"] and not first.context["prev_url"]
    second = admin_client.get("/all/", {"page": "2"})
    assert len(second.context["rows"]) == 1 and second.context["prev_url"] and not second.context["next_url"]
    assert admin_client.get("/all/", {"page": "99"}).context["first"] == 4  # clamped to the last page


def test_empty_database(admin_client, db):
    resp = admin_client.get("/all/")
    assert resp.status_code == 200 and b"No active listings yet." in resp.content


def test_nav_links_to_the_page(admin_client, world):
    assert b'href="/all/"' in admin_client.get("/").content
