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


# --- Theme D: Civile (/propiedad/{slug}-{id}, ?page=N + rel=next; Issue #71) ---

CIVILE = "https://civilepropiedades.com.ar"
CIVILE_P2 = CIVILE + "/comprar?page=2"


def _civile_site():
    from types import SimpleNamespace
    return SimpleNamespace(base_url=CIVILE, site_config={"tokko_category_path": "/comprar"})


def _civile_cards():
    a = TokkoAdapter(_civile_site(), client=None)
    return a, {c.publication_id: c for c in a.parse_cards(fixture("tokko_civile_comprar.html"))}


def _civile_last_page():
    """Page 1 with its "next" link removed: what the final page looks like."""
    import re
    return re.sub(r'<a [^>]*rel="next"[^>]*>.*?</a>', "", fixture("tokko_civile_comprar.html"), flags=re.S)


def test_detects_theme_d_and_keeps_one_card_per_listing():
    a, by = _civile_cards()
    assert a.detected_theme == "d"
    assert len(by) == 12                         # 24 nodes: every card is rendered twice
    assert all(c.native_price is not None for c in by.values())   # the priced copy wins


def test_theme_d_fields():
    _, by = _civile_cards()
    c = by["10327391"]
    assert c.canonical_url == CIVILE + "/propiedad/casa-de-7-ambientes-en-venta-en-villa-urquiza-donado-2800-10327391"
    assert c.operation_type == "sale"
    assert c.property_type == "Casa"
    assert c.neighborhood == "Villa Urquiza"
    assert c.address_block == "Donado 2800"
    assert (c.native_price, c.native_currency) == (Decimal("340000"), "USD")
    assert (c.covered_m2, c.total_m2, c.surface_kind) == (Decimal("291.00"), Decimal("364.00"), "covered")
    assert c.rooms == 7
    assert c.has_core_fields()


def test_theme_d_address_with_floor_and_unit_still_yields_the_neighborhood():
    _, by = _civile_cards()
    c = by["10332080"]                          # slug "...-en-saavedra-holmberg-3495-3-c-10332080"
    assert c.address_block == "Holmberg 3495 3° C"
    assert c.neighborhood == "Saavedra"
    assert c.property_type == "Departamento" and c.rooms == 2


def test_theme_d_land_only_surface_is_total():
    _, by = _civile_cards()
    c = by["10338328"]                          # Terreno: only the "m2" icon, no rooms
    assert (c.covered_m2, c.total_m2, c.surface_kind, c.rooms) == (None, Decimal("121.00"), "total", None)
    assert c.address_block == "Mariano Acha 4000"   # double space collapsed


def test_theme_d_crawl_follows_rel_next_to_the_last_page():
    client = FakeClient({CIVILE + "/comprar": fixture("tokko_civile_comprar.html"), CIVILE_P2: _civile_last_page()})
    result = TokkoAdapter(_civile_site(), client).crawl()
    assert client.calls == [CIVILE + "/comprar", CIVILE_P2]       # ?page=N, not ?p=N
    assert result.complete is True and result.anomaly is False
    assert len(result.listings) == 12


def test_theme_d_broken_next_page_is_never_complete():
    client = FakeClient({CIVILE + "/comprar": fixture("tokko_civile_comprar.html"),
                         CIVILE_P2: "<html><body>" + "x" * 6000 + "</body></html>"})
    result = TokkoAdapter(_civile_site(), client).crawl()
    assert result.complete is False and result.anomaly is True


def test_theme_d_missing_next_page_is_incomplete_not_anomaly():
    client = FakeClient({CIVILE + "/comprar": fixture("tokko_civile_comprar.html")})   # page 2 -> 404
    result = TokkoAdapter(_civile_site(), client).crawl()
    assert result.complete is False and "HTTP 404" in result.note


def test_theme_d_never_follows_an_off_site_next_link():
    page1 = fixture("tokko_civile_comprar.html").replace(
        'href="https://civilepropiedades.com.ar/comprar?page=2" rel="next"', 'href="https://evil.example/x" rel="next"')
    client = FakeClient({CIVILE + "/comprar": page1})
    result = TokkoAdapter(_civile_site(), client).crawl()
    assert client.calls == [CIVILE + "/comprar"]
    assert result.complete is False and "off-site" in result.note


# --- Theme B "card-prop-short-wide" variant (arochapropiedades, Issue #396) --

def test_theme_b_short_wide_variant(fake_site):
    a, cards = _cards(fake_site, "tokko_theme_b_short_wide.html")
    assert a.detected_theme == "b" and len(cards) == 20
    c = {x.publication_id: x for x in cards}["14555341"]
    assert c.operation_type == "sale"
    assert c.property_type == "Casa"                  # p.text-thm
    assert c.address_block == "Pringles  al 1000"     # beside the .flaticon-placeholder pin
    assert c.native_price == Decimal("245000") and c.native_currency == "USD"   # .price-list-tag
    assert c.canonical_url.endswith("/p/14555341-Casa-en-Venta-en-Don-Bosco-Pringles--al-1000")
    by_id = {x.publication_id: x for x in cards}
    assert by_id["2834560"].covered_m2 == Decimal("253")
    assert by_id["5621194"].native_price is None      # "Consulte el precio"
    assert sum(x.has_core_fields() for x in cards) >= 19


def test_theme_b_short_wide_crawl_walks_fragments_to_the_sentinel(fake_site):
    page = fixture("tokko_theme_b_short_wide.html")
    client = FakeClient({
        f"{BASE_URL}/Venta": page,
        f"{BASE_URL}/Venta?p=2": "--NoMoreProperties--",
    })
    result = TokkoAdapter(fake_site, client=client).crawl()
    assert not result.anomaly and result.complete and len(result.listings) == 20
