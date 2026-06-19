"""Offline tests for the config-driven GenericConfigAdapter on Elite (RealHomes)."""
from decimal import Decimal
from types import SimpleNamespace

import pytest

from watcher.models import Platform
from watcher.platforms.generic import GenericConfigAdapter
from watcher.platforms.presets import preset_for

from .conftest import FakeClient, fixture

ELITE_BASE = "https://elitepropiedades.com.ar"


@pytest.fixture
def elite_site():
    return SimpleNamespace(base_url=ELITE_BASE, platform=Platform.REALHOMES)


def _cards(elite_site, name="elite_venta.html"):
    adapter = GenericConfigAdapter(elite_site, client=None, spec=preset_for(Platform.REALHOMES))
    cards = adapter.parse_cards(fixture(name))
    return cards, {c.publication_id: c for c in cards}


def test_developments_skipped(elite_site):
    # 11 .property-item articles; one is property-type-emprendimiento -> skipped.
    cards, by = _cards(elite_site)
    assert len(cards) == 10
    assert "22719" not in by  # the Echeverria development


def test_stable_post_id_not_slug(elite_site):
    _, by = _cards(elite_site)
    assert "25286" in by
    c = by["25286"]
    assert c.publication_id == "25286"  # WordPress post id from post-{N} class
    assert c.canonical_url.startswith(ELITE_BASE + "/propiedad/")


def test_core_fields_and_label_parsing(elite_site):
    _, by = _cards(elite_site)
    c = by["25286"]
    assert c.operation_type == "sale"        # "Venta - U$S"
    assert c.native_currency == "USD"        # from the same label
    assert c.native_price == Decimal("320000")  # "320.000" dot=thousands
    assert c.property_type == "Casa, PH"     # compound type after the dash
    assert c.neighborhood == "Villa Pueyrredon"
    assert c.total_m2 == Decimal("146")
    assert c.surface_kind == "total"
    assert c.rooms == 3


def test_neighborhood_picks_specific_not_province(elite_site):
    # Cards carry property-city-capital-federal AND property-city-villa-urquiza;
    # the specific neighborhood must win and normalize to "Villa Urquiza".
    _, by = _cards(elite_site)
    assert by["24917"].neighborhood == "Villa Urquiza"


def test_consultar_price_is_null():
    # A "Consultar" price must parse to null, not raise (correctly excluded later).
    site = SimpleNamespace(base_url=ELITE_BASE, platform=Platform.REALHOMES)
    html = """
      <article class="property-item post-9 property-type-departamento property-city-villa-urquiza property-status-venta-us">
        <h4><a href="/propiedad/x/">X</a></h4>
        <figcaption class="venta-us">Venta - U$S</figcaption>
        <h5 class="price">Consultar <small> - Departamento</small></h5>
        <span class="property-meta-size">50</span>
        <span class="property-meta-bedrooms">2 Habitaciones</span>
      </article>"""
    adapter = GenericConfigAdapter(site, client=None, spec=preset_for(Platform.REALHOMES))
    c = adapter.parse_cards(html)[0]
    assert c.native_price is None
    assert c.total_m2 == Decimal("50")


def test_crawl_single_page_complete(elite_site):
    routes = {f"{ELITE_BASE}/venta/": fixture("elite_venta.html")}
    result = GenericConfigAdapter(elite_site, FakeClient(routes), spec=preset_for(Platform.REALHOMES)).crawl()
    assert result.complete is True
    assert result.anomaly is False
    assert len(result.listings) == 10
    assert result.pages_fetched == 1


def test_crawl_breakage(elite_site):
    routes = {f"{ELITE_BASE}/venta/": fixture("venta_broken.html")}
    result = GenericConfigAdapter(elite_site, FakeClient(routes), spec=preset_for(Platform.REALHOMES)).crawl()
    assert result.anomaly is True


# --- M4 Part A: detail-page enrichment --------------------------------------

_DUPLEX_URL = (
    ELITE_BASE
    + "/propiedad/duplex-4-amb-con-balcon-terraza-y-cochera-diseno-luz-y-calidad/"
)


def test_detail_fetch_recovers_address(elite_site):
    routes = {
        f"{ELITE_BASE}/venta/": fixture("elite_venta.html"),
        _DUPLEX_URL: fixture("elite_detail.html"),
    }
    client = FakeClient(routes)
    result = GenericConfigAdapter(elite_site, client, spec=preset_for(Platform.REALHOMES)).crawl()
    by = {pl.publication_id: pl for pl in result.listings}
    # The card had no address; the detail page supplies "3100, Ladines, ..."
    assert by["25286"].address_block == "Ladines 3100"
    # detail page for 25286 was actually fetched
    assert _DUPLEX_URL in client.calls


def test_detail_fetch_disabled_makes_no_extra_requests(elite_site):
    spec = preset_for(Platform.REALHOMES)
    spec.pop("detail_fetch")  # simulate detail-fetch OFF
    routes = {f"{ELITE_BASE}/venta/": fixture("elite_venta.html")}
    client = FakeClient(routes)
    GenericConfigAdapter(elite_site, client, spec=spec).crawl()
    assert client.calls == [f"{ELITE_BASE}/venta/"]  # catalog only, no detail pages


@pytest.mark.parametrize("raw,expected", [
    ("3100, Ladines, Villa Pueyrredón, CABA", "Ladines 3100"),   # well-formed (regression)
    ("5430, Echeverría, Villa Urquiza", "Echeverría 5430"),
    ("Echeverría, Villa Urquiza", "Echeverría"),                  # no number -> street only
    ("S/N, Echeverría, Villa Urquiza", "Echeverría"),            # no usable number
    ("Sin número, Donado", "Donado"),
    ("", ""),
    ("Villa Urquiza", "Villa Urquiza"),                          # single token, no mangle
])
def test_realhomes_address_degrades_gracefully(raw, expected):
    from watcher.platforms.generic import _t_realhomes_address
    assert _t_realhomes_address(raw) == expected


def test_tokko_and_pixel_have_no_preset_detail_fetch():
    # Tokko/Pixel use dedicated adapters with no detail-fetch and no preset.
    assert preset_for(Platform.TOKKO) is None
    assert preset_for(Platform.PIXEL) is None
    assert preset_for(Platform.REALHOMES)["detail_fetch"]["enabled"] is True
