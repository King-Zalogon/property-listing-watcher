"""Offline parser tests against saved raw-HTTP fixtures (M1 Changes #3, #4, #6)."""
from decimal import Decimal

import pytest

from watcher.normalize import parse_m2
from watcher.platforms.tokko import TokkoAdapter

from .conftest import BASE_URL, fixture


def _by_id(fake_site, name):
    adapter = TokkoAdapter(fake_site, client=None)
    cards = adapter.parse_cards(fixture(name))
    return cards, {c.publication_id: c for c in cards}


def test_page1_has_20_cards(fake_site):
    cards, _ = _by_id(fake_site, "venta_page1.html")
    assert len(cards) == 20


def test_fragment_p2_parses_with_same_parser(fake_site):
    cards, _ = _by_id(fake_site, "venta_p2.html")
    assert len(cards) == 20  # AJAX fragment uses identical card markup


def test_broken_page_yields_no_cards(fake_site):
    cards, _ = _by_id(fake_site, "venta_broken.html")
    assert cards == []


def test_numeric_publication_id_not_refcode(fake_site):
    # codref for this listing is "HHO6554471"; id must be the numeric "6554471".
    _, by = _by_id(fake_site, "venta_page1.html")
    assert "6554471" in by
    c = by["6554471"]
    assert c.publication_id == "6554471"
    assert c.canonical_url == f"{BASE_URL}/p/6554471-Casa-en-Venta-en-Villa-Devoto-Emilio-Lamarca-al-4900"


def test_core_fields_house(fake_site):
    _, by = _by_id(fake_site, "venta_page1.html")
    c = by["6554471"]
    assert c.property_type == "Casa"
    assert c.operation_type == "sale"
    assert c.neighborhood == "Villa Devoto"
    assert c.native_currency == "USD"
    assert c.native_price == Decimal("218000")  # dot = thousands
    assert c.total_m2 == Decimal("167")
    assert c.surface_kind == "total"  # suptotalconst icon
    assert c.rooms == 3  # dormitorios icon


def test_m2_decimal_dot(fake_site):
    _, by = _by_id(fake_site, "venta_page1.html")
    assert by["7928714"].total_m2 == Decimal("149.67")  # dot = decimal here
    assert by["8047367"].total_m2 == Decimal("47.46")


def test_m2_with_mts_prefix_and_period():
    assert parse_m2("mts. 6.00") == Decimal("6.00")


def test_dual_money_takes_sale_price_not_expensas(fake_site):
    # Cochera card: prop-data2 holds expensas "$ 60.000" (ARS); price is USD17.000.
    _, by = _by_id(fake_site, "venta_page1.html")
    c = by["3859171"]
    assert c.native_currency == "USD"
    assert c.native_price == Decimal("17000")   # NOT 60000
    assert c.rooms is None                       # expensas icon -> not rooms
    assert c.covered_m2 == Decimal("10")         # supcubierta icon
    assert c.surface_kind == "covered"


def test_neighborhood_normalization_urquiza_r(fake_site):
    # tipo-ub reads "Urquiza R, Villa Urquiza" -> canonical "Villa Urquiza".
    _, by = _by_id(fake_site, "venta_page1.html")
    assert by["2548556"].neighborhood == "Villa Urquiza"
    # and the directly-named variant too
    assert by["8047367"].neighborhood == "Villa Urquiza"


def test_developments_page_yields_no_cards(fake_site):
    # /Emprendimientos uses a different template (no li[prop-id]); it must be
    # skipped cleanly, never mis-parsed as units (M1 Change #7 / A2).
    cards, _ = _by_id(fake_site, "hakim_emprendimientos.html")
    assert cards == []


def test_all_page1_listings_have_core_fields(fake_site):
    cards, _ = _by_id(fake_site, "venta_page1.html")
    assert all(c.has_core_fields() for c in cards)
    assert all(c.operation_type == "sale" for c in cards)


@pytest.mark.parametrize("text, amount, currency", [
    ("Dólares 90.000", "90000", "USD"),
    ("DOLARES 90.000", "90000", "USD"),
    ("US$ 1,200,000", "1200000", "USD"),
    ("USD 78.5K", "78500", "USD"),
    ("USD 78,5K", "78500", "USD"),
    ("USD 1,5 millones", "1500000", "USD"),
    ("$ 1.5 M", "1500000", "ARS"),
    ("USD 120.500,50", "120500.50", "USD"),
    ("U$S 1.200.000", "1200000", "USD"),
    ("USD 95.000.-", "95000", "USD"),
])
def test_parse_price_argentine_and_portal_formats(text, amount, currency):
    from decimal import Decimal

    from watcher.normalize import parse_price

    assert parse_price(text) == (Decimal(amount), currency)


@pytest.mark.parametrize("text", ["$ 85 m", "USD 90 m", "USD 90 m2"])
def test_parse_price_lowercase_m_is_not_millions(text):
    from watcher.normalize import parse_price

    amount, _ = parse_price(text)
    assert amount is not None and amount < 1000
