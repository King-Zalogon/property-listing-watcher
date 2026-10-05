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


def _many(site, count):
    for i in range(count):
        _listing(site, f"bulk{i}", "Palermo", street=f"Bulk{i:03d}")


def test_fifty_rows_per_page_by_default_with_the_page_count(admin_client, world):
    _many(world["match"].site, 56)                       # 60 active in all (4 from the fixture + 56)
    resp = admin_client.get("/all/")
    assert resp.context["size"] == 50 and len(resp.context["rows"]) == 50
    assert resp.context["pages"] == 2 and b"Page 1 of 2" in resp.content
    second = admin_client.get("/all/", {"page": "2"})
    assert len(second.context["rows"]) == 10 and b"Page 2 of 2" in second.content
    assert not second.context["next_url"] and second.context["prev_url"]


@pytest.mark.parametrize("size, pages, first_page_rows", [(25, 3, 25), (50, 2, 50), (100, 1, 60)])
def test_the_page_size_can_be_25_50_or_100(admin_client, world, size, pages, first_page_rows):
    _many(world["match"].site, 56)
    resp = admin_client.get("/all/", {"size": size})
    assert resp.context["size"] == size and resp.context["pages"] == pages
    assert len(resp.context["rows"]) == first_page_rows
    assert f"Page 1 of {pages}".encode() in resp.content


def test_the_chosen_page_size_is_remembered_and_odd_sizes_are_ignored(admin_client, world):
    _many(world["match"].site, 56)
    admin_client.get("/all/", {"size": "25"})
    assert admin_client.get("/all/").context["size"] == 25                 # remembered for the session
    assert admin_client.get("/all/", {"size": "7"}).context["size"] == 25  # not an offered size: ignored
    assert admin_client.get("/all/", {"size": "abc"}).context["size"] == 25


def test_the_page_links_keep_the_filters_and_the_size_and_a_past_the_end_page_is_clamped(admin_client, world):
    _many(world["match"].site, 56)
    resp = admin_client.get("/all/", {"size": "25", "hood": "Palermo", "sort": "price"})
    assert resp.context["pages"] == 3
    html = resp.content.decode()
    assert "hood=Palermo" in html and "size=25" in html and "sort=price" in html and "page=2" in html
    last = admin_client.get("/all/", {"size": "25", "hood": "Palermo", "page": "99"})
    assert last.context["page"] == 3 and len(last.context["rows"]) == 56 - 50


def test_page_window_matches_the_web_pager():
    assert all_listings.page_window(1, 1) == [1]
    assert all_listings.page_window(1, 5) == [1, 2, 3, None, 5]
    assert all_listings.page_window(6, 120) == [1, None, 4, 5, 6, 7, 8, None, 120]
    assert all_listings.page_window(120, 120) == [1, None, 118, 119, 120]
    assert all_listings.page_count(0, 50) == 1 and all_listings.page_count(51, 50) == 2


def test_empty_database(admin_client, db):
    resp = admin_client.get("/all/")
    assert resp.status_code == 200 and b"No active listings yet." in resp.content


def test_nav_links_to_the_page(admin_client, world):
    assert b'href="/all/"' in admin_client.get("/").content
