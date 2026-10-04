"""Offline Pixel (Mandia) parser + crawl tests against saved raw-HTTP fixtures."""
from decimal import Decimal
from types import SimpleNamespace

import pytest

from watcher.platforms.pixel import PixelAdapter

from .conftest import FakeClient, fixture

PIXEL_BASE = "https://mandiapropiedades.com"


@pytest.fixture
def pixel_site():
    return SimpleNamespace(base_url=PIXEL_BASE, site_config={"user_id": "600"})


def _cards(pixel_site, name):
    adapter = PixelAdapter(pixel_site, client=None)
    cards = adapter.parse_cards(fixture(name))
    return cards, {c.publication_id: c for c in cards}


def test_page_card_counts(pixel_site):
    assert len(_cards(pixel_site, "mandia_sale_p1.html")[0]) == 9
    assert len(_cards(pixel_site, "mandia_sale_p2.html")[0]) == 8


def test_stable_codigo_id_not_slug(pixel_site):
    _, by = _cards(pixel_site, "mandia_sale_p1.html")
    assert "63641" in by
    c = by["63641"]
    assert c.publication_id == "63641"  # Código, not the /ad/ slug
    assert "/ad/" in c.canonical_url
    assert c.canonical_url.startswith(PIXEL_BASE)


def test_core_fields_and_ar_formats(pixel_site):
    _, by = _cards(pixel_site, "mandia_sale_p1.html")
    c = by["63641"]
    assert c.property_type == "PH"
    assert c.operation_type == "sale"
    assert c.neighborhood == "Villa del Parque"
    assert c.address_block == "Av. San Martin 4978"
    assert c.native_currency == "USD"
    assert c.native_price == Decimal("142000")  # dot = thousands
    assert c.total_m2 == Decimal("176.71")      # dot = decimal
    assert c.surface_kind == "total"
    assert c.rooms == 3


def test_sold_and_reserved_badges(pixel_site):
    _, by = _cards(pixel_site, "mandia_sale_p1.html")
    assert by["63641"].availability == "sold"       # "Vendido"
    assert by["199168"].availability == "reserved"  # "Reservado"


def test_address_with_internal_commas_preserved(pixel_site):
    _, by = _cards(pixel_site, "mandia_sale_p1.html")
    c = by["190162"]
    assert c.neighborhood == "Villa Pueyrredón"
    assert c.address_block.startswith("Bolivia 4333")  # split on first comma only


def test_villa_urquiza_normalization(pixel_site):
    _, by = _cards(pixel_site, "mandia_sale_p1.html")
    assert any(c.neighborhood == "Villa Urquiza" for c in by.values())


def test_all_cards_have_core_fields(pixel_site):
    cards, _ = _cards(pixel_site, "mandia_sale_p1.html")
    assert all(c.has_core_fields() for c in cards)


# --- crawl (page walk) ---

def _routes():
    base = f"{PIXEL_BASE}/listing?user_id=600&purpose=sale"
    return {
        base: fixture("mandia_sale_p1.html"),
        f"{base}&page=2": fixture("mandia_sale_p2.html"),
    }


def test_crawl_walks_until_no_next(pixel_site):
    result = PixelAdapter(pixel_site, FakeClient(_routes())).crawl()
    assert result.complete is True
    assert result.anomaly is False
    assert len(result.listings) == 17  # 9 + 8 distinct
    assert result.pages_fetched == 2


def test_crawl_breakage_on_broken_page(pixel_site):
    routes = {f"{PIXEL_BASE}/listing?user_id=600&purpose=sale": fixture("venta_broken.html")}
    result = PixelAdapter(pixel_site, FakeClient(routes)).crawl()
    assert result.anomaly is True
    assert result.listings == []
