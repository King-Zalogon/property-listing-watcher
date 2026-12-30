"""Offline tests for the batch-onboarding Group B/C specs, against real
(recon-captured, trimmed) HTML fixtures -- same convention as test_realhomes.py."""
from decimal import Decimal
from types import SimpleNamespace

from watcher.models import Platform
from watcher.platforms.detector import detect_platform
from watcher.platforms.generic import GenericConfigAdapter
from watcher.platforms.presets import preset_for
from watcher.platforms.site_specs import spec_for_host

from .conftest import FakeClient, fixture


def _cards(base_url, spec, html_fixture):
    site = SimpleNamespace(base_url=base_url, platform="other")
    adapter = GenericConfigAdapter(site, client=None, spec=spec)
    return adapter.parse_cards(fixture(html_fixture))


# --- Mapaprop (Quercia) ------------------------------------------------------

QUERCIA_BASE = "https://quercia.com.ar"


def test_mapaprop_preset_registered():
    assert preset_for("mapaprop") is not None


def test_quercia_core_fields():
    cards = _cards(QUERCIA_BASE, preset_for("mapaprop"), "quercia_venta.html")
    by = {c.publication_id: c for c in cards}
    assert "2615920" in by  # the div's numeric id, not the URL slug's other numbers
    c = by["2615920"]
    assert c.canonical_url == QUERCIA_BASE + "/propiedad/venta-de-departamento-en-villa-urquiza-capital-federal-683-2615920"
    assert c.operation_type == "sale"
    assert c.property_type == "Departamento"
    assert c.neighborhood == "Villa Urquiza"
    assert c.address_block == "Altolaguirre 3125 1\xba B"
    assert c.native_price == Decimal("82000")
    assert c.native_currency == "USD"
    assert c.rooms == 1
    assert c.has_core_fields()


def test_quercia_ph_type_from_slug():
    by = {c.publication_id: c for c in _cards(QUERCIA_BASE, preset_for("mapaprop"), "quercia_venta.html")}
    assert by["2614470"].property_type == "Ph"
    assert by["2614470"].neighborhood == "Villa Pueyrredon"


# --- Guimat -------------------------------------------------------------

GUIMAT_BASE = "https://guimatpropiedades.com.ar"


def test_guimat_spec_registered():
    assert spec_for_host("guimatpropiedades.com.ar") is not None
    assert spec_for_host("www.guimatpropiedades.com.ar") is not None  # www-stripping


def test_guimat_core_fields_and_intl_price():
    cards = _cards(GUIMAT_BASE, spec_for_host("guimatpropiedades.com.ar"), "guimat_venta.html")
    by = {c.publication_id: c for c in cards}
    assert "5063383" in by
    c = by["5063383"]
    assert c.canonical_url == GUIMAT_BASE + "/propiedad/ver/5063383"
    assert c.operation_type == "sale"
    assert c.property_type == "Departamento"
    assert c.neighborhood == "Villa Urquiza"
    # comma-thousands ("U$S 132,000"), not the AR dot-thousands convention
    assert c.native_price == Decimal("132000")
    assert c.native_currency == "USD"
    assert c.covered_m2 == Decimal("40.80")
    assert c.surface_kind == "covered"
    assert c.rooms == 1
    assert c.has_core_fields()


# --- Vega Vende ---------------------------------------------------------

VEGA_BASE = "https://vegavende.com"


def test_vegavende_core_fields_and_intl_price():
    cards = _cards(VEGA_BASE, spec_for_host("vegavende.com"), "vegavende_venta.html")
    assert len(cards) >= 1
    c = cards[0]
    assert c.publication_id == "4167"
    assert c.canonical_url == "https://vegavende.com/propiedad/4167"
    assert c.operation_type == "sale"
    assert c.neighborhood == "Villa Urquiza"
    assert c.address_block == "GUEVARA 1600"
    assert c.native_price == Decimal("15000")  # comma-thousands
    assert c.native_currency == "USD"
    assert c.has_core_fields()


def test_vegavende_detail_fetch_recovers_surface():
    spec = spec_for_host("vegavende.com")
    routes = {
        VEGA_BASE + "/propiedades/compra": fixture("vegavende_venta.html"),
        "https://vegavende.com/propiedad/4167": fixture("vegavende_detail_snippet.html"),
    }
    site = SimpleNamespace(base_url=VEGA_BASE, platform="other")
    client = FakeClient(routes)
    result = GenericConfigAdapter(site, client, spec=spec).crawl()
    by = {pl.publication_id: pl for pl in result.listings}
    c = by["4167"]
    assert c.covered_m2 == Decimal("74.34")
    assert c.total_m2 == Decimal("80.22")


# --- Migliorisi -----------------------------------------------------------

MIGLIORISI_BASE = "https://migliorisi.com.ar"


def test_migliorisi_core_fields():
    cards = _cards(MIGLIORISI_BASE, spec_for_host("migliorisi.com.ar"), "migliorisi_venta.html")
    by = {c.publication_id: c for c in cards}
    assert "a4239" in by
    c = by["a4239"]
    assert c.canonical_url.startswith(MIGLIORISI_BASE + "/propiedad/ver/a4239/")
    assert c.operation_type == "sale"
    assert c.property_type == "Departamento"
    assert c.neighborhood == "Villa Crespo"
    assert c.address_block == "CORRIENTES al 6000"
    assert c.native_price == Decimal("168000")  # AR dot-thousands, unaffected
    assert c.native_currency == "USD"
    assert c.rooms == 4
    assert c.has_core_fields()


# --- Marcolini ------------------------------------------------------------
# Issue #94: the site was rebuilt as a Laravel + Inertia app; the old WordPress page
# (/inmuebles/, fixture marcolini_inmuebles.html) 404s, so these tests now cover the embedded
# page-props JSON of /resultados-de-busqueda?operacion=venta.

MARCOLINI_BASE = "https://marcoliniprop.com"


def test_marcolini_spec_registered_and_structured():
    spec = spec_for_host("marcoliniprop.com")
    assert spec is not None and spec["source_type"] == "structured"
    assert spec["enumeration"]["index_urls"] == ["/resultados-de-busqueda?operacion=venta"]


def test_marcolini_embedded_json_fields():
    cards = _cards(MARCOLINI_BASE, spec_for_host("marcoliniprop.com"), "marcolini_resultados_venta.html")
    assert len(cards) == 9 and len({c.publication_id for c in cards}) == 9
    by = {c.publication_id: c for c in cards}
    c = by["lp808018"]
    assert c.canonical_url == (
        "https://marcoliniprop.com/inmueble/casa-venta-7-ambientes-villa-urquiza-capital-federal-buenos-aires-lp808018")
    assert c.operation_type == "sale" and c.property_type == "Casa"
    assert c.neighborhood == "Villa Urquiza" and c.address_block == "Quesada 5200"
    assert c.native_price == Decimal("795000") and c.native_currency == "USD"
    assert c.total_m2 == Decimal("403.00") and c.rooms == 7
    d = by["lp835072"]
    assert d.property_type == "Departamento" and d.native_price == Decimal("107000") and d.rooms == 2
    assert all(x.has_core_fields() and x.operation_type == "sale" for x in cards)


def test_marcolini_crawl_walks_inertia_pages_until_an_empty_one():
    from watcher.tests.conftest import FakeClient

    page1 = fixture("marcolini_resultados_venta.html")
    base = "https://marcoliniprop.com/resultados-de-busqueda?operacion=venta"
    client = FakeClient({base: page1, base + "&page=2": page1.replace("-lp", "-lp9")})
    result = GenericConfigAdapter(
        SimpleNamespace(base_url=MARCOLINI_BASE, platform="other"), client, spec=spec_for_host("marcoliniprop.com")
    ).crawl()
    assert len(result.listings) == 18 and result.complete          # page 3 is a 404 -> end of the index
    assert client.calls[1].endswith("operacion=venta&page=2")


# --- Houzez (Curcio / Horanis / Lopez Magnolio) -----------------------------
# Recon expected these three to run RealHomes; a live dry-run found they
# actually run the Houzez WP theme instead -- a real preset, not a one-off.

CURCIO_BASE = "https://curciopropiedades.com"


def test_houzez_preset_registered():
    assert preset_for(Platform.HOUZEZ) is not None


def test_detector_distinguishes_houzez_from_realhomes():
    # The card fixture is a trimmed snippet (no <head>/theme assets); the real
    # fingerprint lives in the page's asset URLs, e.g. wp-content/themes/houzez.
    html = '<html><head><link href="/wp-content/themes/houzez/style.css"></head><body></body></html>'
    assert detect_platform(html) == Platform.HOUZEZ
    assert detect_platform(fixture("elite_venta.html")) == Platform.REALHOMES


def test_houzez_core_fields():
    cards = _cards(CURCIO_BASE, preset_for(Platform.HOUZEZ), "houzez_ventas.html")
    by = {c.publication_id: c for c in cards}
    assert "28263" in by  # Houzez's own data-hz-id, stable across theme updates
    c = by["28263"]
    assert c.canonical_url == CURCIO_BASE + "/property/venta-casa-4-ambientes-toda-en-planta-baja-en-villa-lugano-caba/"
    assert c.operation_type == "sale"  # "Ventas" (plural label)
    assert c.property_type == "Casa"
    assert c.neighborhood == "Villa Lugano"
    assert c.address_block == "Av. Larraz\xe1bal 2800"
    assert c.native_price == Decimal("170000")  # AR dot-thousands
    assert c.native_currency == "USD"
    assert c.total_m2 == Decimal("352")
    assert c.surface_kind == "total"
    assert c.rooms == 4
    assert c.has_core_fields()


def test_houzez_horanis_variant_different_markup_shape():
    # Horanis: no <span> inside <address>, li.item-price (not -text), and a
    # title with no trailing ", CABA" -- all confirmed live via a dry-run.
    from watcher.platforms.site_specs import spec_for_host

    horanis_base = "https://horanis.ar"
    cards = _cards(horanis_base, spec_for_host("horanis.ar"), "houzez_horanis_venta.html")
    by = {c.publication_id: c for c in cards}
    assert "hz-13475" in by
    c = by["hz-13475"]
    assert c.operation_type == "sale"  # "En venta" label
    assert c.address_block == "manzanares y cabildo, N\xfa\xf1ez, Capital Federal"
    assert c.neighborhood == "N\xfa\xf1ez"  # last "en X" in the title, no ", CABA" suffix
    assert c.native_price == Decimal("114000")
    assert c.native_currency == "USD"
    assert c.total_m2 == Decimal("30.00")
    assert c.rooms == 1
    assert c.has_core_fields()


# --- Raulpita (Issue #29) -----------------------------------------------------

RAULPITA_BASE = "https://raulpita.com"


def _raulpita():
    return {c.publication_id: c for c in
            _cards(RAULPITA_BASE, spec_for_host("raulpita.com"), "raulpita_venta.html")}


def test_raulpita_spec_registered_and_detected_as_houzez():
    assert spec_for_host("www.raulpita.com") is not None
    assert detect_platform(fixture("raulpita_venta.html")) == Platform.HOUZEZ


def test_raulpita_parses_all_six_cards():
    assert len(_raulpita()) == 6


def test_raulpita_core_fields():
    c = _raulpita()["20903"]
    assert c.canonical_url == RAULPITA_BASE + "/Propiedad/semipiso-3-amb-65-m2-balcon-belgrano/"
    assert c.operation_type == "sale"
    assert c.property_type == "Departamento"
    assert c.neighborhood == "Belgrano"  # last en-dash segment of the title
    assert c.address_block == "Franklin D. Roosevelt 2800, Belgrano"
    assert c.native_price == Decimal("178000")  # "U$D178,000": comma-thousands, USD
    assert c.native_currency == "USD"
    assert c.total_m2 == Decimal("65")
    assert c.surface_kind == "total"
    assert c.rooms == 2
    assert c.has_core_fields()


def test_raulpita_card_without_bedrooms_and_long_address():
    by = _raulpita()
    assert by["20876"].rooms == 3  # office: no bedrooms line, its title says "3 amb" (Issue #449)
    assert by["20774"].neighborhood == "Colegiales"
    assert by["20638"].neighborhood == "Saavedra"
    assert all(c.native_currency == "USD" for c in by.values())
    assert all(c.native_price and c.native_price > 1000 for c in by.values())


def test_parse_price_treats_u_dollar_d_as_usd():
    from watcher.normalize import parse_price

    assert parse_price("U$D178,000")[1] == "USD"
    assert parse_price("U$D 120.000") == (Decimal("120000"), "USD")


# Detail pages: bounded refresh per listing (owner data, 2026-10-10: 441 units had no surface).

MIG_INDEX = MIGLIORISI_BASE + "/listado-de-propiedades/venta/departamentos/"
MIG_DETAIL = MIGLIORISI_BASE + "/propiedad/ver/a4239/departamento-4-ambientes-venta-villa-crespo-corrientes-al-6000"


def _migliorisi_crawl(site, spec=None, details=None):
    routes = {MIG_INDEX: fixture("migliorisi_venta.html"), MIG_INDEX + "2": "<html><body></body></html>",
              **(details or {MIG_DETAIL: fixture("migliorisi_detail_snippet.html")})}
    client = FakeClient(routes)
    result = GenericConfigAdapter(site, client, spec=spec or spec_for_host("migliorisi.com.ar")).crawl()
    return {pl.publication_id: pl for pl in result.listings}, [u for u in client.calls if "/propiedad/" in u], result


def test_migliorisi_detail_fetch_recovers_surface():
    site = SimpleNamespace(base_url=MIGLIORISI_BASE, platform="other")
    by, detail_calls, result = _migliorisi_crawl(site)
    assert result.complete
    assert by["a4239"].covered_m2 == Decimal("30") and by["a4239"].surface_kind == "covered"
    assert by["a4239"].attribute_sources["detail_fetched"]
    assert len(detail_calls) == 4                     # every card lacks a surface: each page once


def test_detail_fetches_are_capped_per_run():
    import copy

    spec = copy.deepcopy(spec_for_host("migliorisi.com.ar"))
    spec["detail_fetch"]["max_per_run"] = 2
    site = SimpleNamespace(base_url=MIGLIORISI_BASE, platform="other")
    _, detail_calls, _ = _migliorisi_crawl(site, spec=spec)
    assert len(detail_calls) == 2


def test_unversioned_detail_markers_do_not_prevent_refresh(db):
    from watcher.models import Listing, Observation, Operation, Site

    site = Site.objects.create(name="Migliorisi", base_url=MIGLIORISI_BASE, platform="other")
    for pid, sources, m2 in (("a4239", {"detail_fetched": "2026-10-10"}, Decimal("30")),
                             ("a14480", {"detail_fetched": "2026-10-10"}, None),   # fetched, had none
                             ("a18149", {}, None)):                                # never fetched
        li = Listing.objects.create(site=site, publication_id=pid, canonical_url=f"{MIGLIORISI_BASE}/x/{pid}",
                                    operation_type=Operation.SALE)
        Observation.objects.create(listing=li, native_price=Decimal("100000"), native_currency="USD",
                                   covered_m2=m2, attribute_sources=sources)
    by, detail_calls, _ = _migliorisi_crawl(site, details={})
    assert by["a4239"].covered_m2 == Decimal("30")
    assert sorted(u.split("/ver/")[1].split("/")[0] for u in detail_calls) == ["a14480", "a18149", "a18332", "a4239"]


def test_detail_refresh_lifecycle_and_discovery_priority(db):
    from datetime import timedelta

    from django.utils import timezone

    from watcher.models import DetailRefresh, Site, SiteConfig
    from watcher.services.ingest import ingest_site

    site = Site.objects.create(name="Migliorisi", base_url=MIGLIORISI_BASE, platform="other")
    config = SiteConfig.objects.create(site=site, spec=spec_for_host("migliorisi.com.ar"))
    html = fixture("migliorisi_detail_snippet.html")

    def crawl(body):
        client = FakeClient({MIG_INDEX: fixture("migliorisi_venta.html"), MIG_INDEX + "2": "<body></body>",
                             MIG_DETAIL: body})
        result = ingest_site(site, client=client)
        assert result.complete and result.seen == 4
        assert client.calls[:2] == [MIG_INDEX, MIG_INDEX + "2"]
        return client.calls[2:]

    assert len(crawl(html)) == 4
    state = DetailRefresh.objects.get(listing__publication_id="a4239")
    assert state.last_success and state.facts["covered_m2"] == "30"
    failed = DetailRefresh.objects.get(listing__publication_id="a14480")
    assert not failed.last_success and failed.missing and failed.failures == 1
    assert crawl("unused") == []
    assert state.listing.observations.first().covered_m2 == Decimal("30")
    failed.failures = 6
    failed.retry_at = timezone.now()
    failed.save()
    assert "a14480" in crawl(html)[0]
    failed.refresh_from_db()
    assert timedelta(minutes=59) < failed.retry_at - timezone.now() <= timedelta(hours=1)

    state.last_success = timezone.now() - timedelta(days=31)
    state.retry_at = timezone.now()
    state.save()
    assert crawl("<body>surface absent</body>") == [MIG_DETAIL]
    assert state.listing.observations.first().covered_m2 is None
    state.refresh_from_db()
    state.retry_at = timezone.now()
    state.save()
    assert crawl(html.replace("30 m2", "42 m2")) == [MIG_DETAIL]
    assert state.listing.observations.first().covered_m2 == Decimal("42")
    config.spec["detail_fetch"]["version"] = 2
    assert len(crawl(html)) == 4


def test_new_detail_precedes_due_retries(db):
    from datetime import timedelta

    from django.utils import timezone

    from watcher.models import DetailRefresh, Site, SiteConfig
    from watcher.services.ingest import ingest_site

    site = Site.objects.create(name="Priority", base_url=MIGLIORISI_BASE, platform="other")
    config = SiteConfig.objects.create(site=site, spec=spec_for_host("migliorisi.com.ar"))
    pages = {MIG_INDEX: fixture("migliorisi_venta.html"), MIG_INDEX + "2": "<body></body>"}
    ingest_site(site, client=FakeClient(pages))
    DetailRefresh.objects.update(retry_at=timezone.now() - timedelta(days=1))
    pages[MIG_INDEX] = pages[MIG_INDEX].replace("a18332", "a99999")
    config.spec["detail_fetch"]["max_per_run"] = 1
    client = FakeClient(pages)
    ingest_site(site, client=client)
    assert len(client.calls) == 3 and "a99999" in client.calls[-1]
