"""Prompt #26: Tokko Theme B / Theme C parsing + theme detection + breakage.

Fixtures are real cards saved from the live sites (ZS = Theme B; Beit + Lincoln
= Theme C, two field-placement variants). Classic-theme coverage stays in
test_parse.py / test_crawl.py (regression: those must remain green)."""
from decimal import Decimal

from watcher.platforms.tokko import TokkoAdapter

from .conftest import BASE_URL, FakeClient, fixture


def _cards(fake_site, name):
    a = TokkoAdapter(fake_site, client=None)
    return a, a.parse_cards(fixture(name))


# --- theme detection --------------------------------------------------------

def test_detects_theme_b(fake_site):
    a, cards = _cards(fake_site, "tokko_theme_b.html")
    assert a.detected_theme == "b" and len(cards) == 3


def test_detects_theme_c(fake_site):
    a, cards = _cards(fake_site, "tokko_theme_c_beit.html")
    assert a.detected_theme == "c" and len(cards) == 3


def test_detects_classic(fake_site):
    a, cards = _cards(fake_site, "venta_page1.html")
    assert a.detected_theme == "classic" and len(cards) == 20   # unchanged


# --- Theme B field extraction (ZS) ------------------------------------------

def test_theme_b_fields(fake_site):
    _, cards = _cards(fake_site, "tokko_theme_b.html")
    c = {x.publication_id: x for x in cards}["7457107"]
    assert c.operation_type == "sale"
    assert c.property_type == "Departamento"
    assert c.neighborhood == "San Telmo"              # slug tail minus .card-address
    assert c.address_block == "Cochabamba al 500"
    assert c.native_currency == "USD"
    assert c.native_price == Decimal("169000")        # .fp_price, no expensas trap
    assert c.total_m2 == Decimal("97") and c.surface_kind == "total"
    assert c.rooms == 3
    assert c.canonical_url.endswith("/p/7457107-Departamento-en-Venta-en-San-Telmo-Cochabamba-al-500")
    assert all(x.has_core_fields() for x in cards)


# --- Theme C field extraction, both variants --------------------------------

def test_theme_c_beit_variant(fake_site):
    _, cards = _cards(fake_site, "tokko_theme_c_beit.html")
    c = {x.publication_id: x for x in cards}["7547068"]
    assert c.operation_type == "sale"
    assert c.property_type == "Departamento"
    assert c.neighborhood == "Nuñez"
    assert c.address_block == "NUÑEZ al 2300"          # right of the "|" in .prop_dir
    assert c.native_price == Decimal("220000") and c.native_currency == "USD"
    assert c.covered_m2 == Decimal("63.0") and c.surface_kind == "covered"
    assert all(x.has_core_fields() for x in cards)


def test_theme_c_lincoln_variant(fake_site):
    # Lincoln swaps .prop_titulo/.prop_dir vs Beit and emits 'Superficie
    # cubierta: 0.0' -> must fall through to the total figure.
    _, cards = _cards(fake_site, "tokko_theme_c_lincoln.html")
    c = {x.publication_id: x for x in cards}["8017577"]
    assert c.property_type == "Casa"
    assert c.neighborhood == "Villa Devoto"
    assert c.address_block == "Pedro Morán al 4300"    # from .prop_titulo (no "|")
    assert c.native_price == Decimal("790000")
    assert c.total_m2 == Decimal("258.0") and c.surface_kind == "total"  # 0.0 covered skipped
    assert c.rooms == 4


# --- breakage: a matched theme with degenerate cards is still an anomaly -----

def test_theme_match_with_degenerate_cards_is_anomaly(fake_site):
    # div[prop-id].fp_price matches Theme B, but the card has no /p/ link ->
    # no canonical_url / no slug -> no core fields -> parse anomaly (pause).
    client = FakeClient({f"{BASE_URL}/Venta": fixture("tokko_theme_b_degenerate.html")})
    result = TokkoAdapter(fake_site, client).crawl()
    assert result.anomaly is True
    assert result.complete is False
    assert "core fields" in result.note


# --- Theme B crawl walk (real page1 + sentinel end) -------------------------

def test_theme_b_crawl_completes(fake_site):
    client = FakeClient({
        f"{BASE_URL}/Venta": fixture("tokko_theme_b.html"),
        f"{BASE_URL}/Venta?p=2": fixture("venta_end.html"),   # sentinel fragment
    })
    result = TokkoAdapter(fake_site, client).crawl()
    assert result.complete is True and result.anomaly is False
    assert len(result.listings) == 3
