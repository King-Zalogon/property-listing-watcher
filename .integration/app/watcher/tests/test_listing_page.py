"""Listing detail page + price-history change points and chart geometry."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from watcher.models import DuplicateFlag, Listing, Observation, Operation, Platform, Site
from watcher.services.price_history import build_chart, nice_ticks, price_points

pytestmark = pytest.mark.django_db


@pytest.fixture
def listing():
    site = Site.objects.create(name="Hakim", base_url="https://h", platform=Platform.TOKKO)
    now = timezone.now()
    listing = Listing.objects.create(
        site=site, publication_id="1", canonical_url="https://h/p/1", operation_type=Operation.SALE,
        property_type="Departamento", neighborhood="Villa Urquiza", address_block="Monroe al 5100",
        first_seen=now - timedelta(days=10), last_seen=now)
    for days, price in ((10, "84000"), (8, "84000"), (5, "82000"), (2, None), (0, "78500")):
        Observation.objects.create(listing=listing, native_price=price and Decimal(price),
                                   native_currency="USD", covered_m2=Decimal("61.5"),
                                   surface_kind="covered", scraped_at=now - timedelta(days=days))
    return listing


def test_price_points_collapse_repeats_and_skip_missing(listing):
    pts = price_points(listing)
    assert [p.price for p in pts] == [Decimal("84000"), Decimal("82000"), Decimal("78500")]
    assert pts[0].delta_pct is None
    assert round(pts[1].delta_pct, 1) == -2.4
    assert round(pts[2].delta_pct, 1) == -4.3


def test_nice_ticks_cover_range_with_round_steps():
    assert nice_ticks(78500, 84000) == [78000, 80000, 82000, 84000]
    flat = nice_ticks(50000, 50000)          # a single price still gets a scale
    assert flat[0] < 50000 < flat[-1]


def test_build_chart_step_path_spans_to_last_seen(listing):
    chart = build_chart(price_points(listing), listing.last_seen, width=720, height=240)
    assert chart.line_path.startswith("M72.0,")
    assert chart.line_path.count("H") == 3        # two steps + run to the end
    assert chart.markers[0]["x"] == 72.0
    assert chart.end["x"] == 704.0                # width - right padding
    ys = [m["y"] for m in chart.markers]
    assert ys[0] < ys[1] < ys[2]                  # falling price -> lower on screen


def test_build_chart_none_without_prices():
    assert build_chart([], timezone.now()) is None


def test_listing_page_renders_history_and_twins(admin_client, listing):
    other_site = Site.objects.create(name="Mandia", base_url="https://m", platform=Platform.PIXEL)
    twin = Listing.objects.create(site=other_site, publication_id="m1", canonical_url="https://m/1",
                                  operation_type=Operation.SALE, address_block="Monroe al 5100")
    DuplicateFlag.objects.create(listing_a=listing, listing_b=twin, match_reason="same block")
    body = admin_client.get(f"/listing/{listing.pk}/").content.decode()
    assert "Price history" in body
    assert "USD 78.500" in body                   # current price, es-ar grouping
    assert "-6,5%" in body                        # change since first seen
    assert "2 price change(s)" in body
    assert 'cx="72.0"' in body                    # SVG coords not localized (no "72,0")
    assert "pending review" in body and f"/listing/{twin.pk}/" in body


def test_listing_page_404_and_login(client, admin_client):
    assert admin_client.get("/listing/999/").status_code == 404
    assert client.get("/listing/1/").status_code == 302


def test_matches_links_to_listing_page(admin_client, listing):
    from watcher.models import Currency, SearchCriteria
    SearchCriteria.objects.create(name="vu", neighborhoods=["Villa Urquiza"],
                                  operation_type=Operation.SALE, price_currency=Currency.USD)
    body = admin_client.get("/").content.decode()
    assert f'href="/listing/{listing.pk}/"' in body


def test_seen_toggle_returns_to_listing_page(admin_client, listing):
    resp = admin_client.post("/matches/seen/", {"listing_id": listing.pk, "seen": "on",
                                                "next": f"/listing/{listing.pk}/"})
    assert resp.url == f"/listing/{listing.pk}/"
    listing.refresh_from_db()
    assert listing.seen is True
    # An off-site "next" is ignored.
    resp = admin_client.post("/matches/seen/", {"listing_id": listing.pk, "next": "https://evil.example/"})
    assert resp.url == "/"
