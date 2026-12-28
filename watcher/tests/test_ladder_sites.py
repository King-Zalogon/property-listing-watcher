"""Issue #89: specs found by the onboarding ladder's rung 3b synthesizer, plus the engine fixes the
probe exposed (US$ currency, pagination URL building, zero-based pagination detection).

Fixtures are the live catalog pages (page 1), trimmed: no images, scripts, emails or phone numbers."""
from decimal import Decimal
from types import SimpleNamespace

import pytest

from watcher.normalize import parse_price
from watcher.onboarding import synth
from watcher.platforms.generic import GenericConfigAdapter
from watcher.platforms.site_specs import spec_for_host

from .conftest import FakeClient, FakeResponse, fixture


def _adapter(host, client=None):
    site = SimpleNamespace(base_url=f"https://{host}", platform="other")
    return GenericConfigAdapter(site, client, spec=spec_for_host(host))


def _cards(host, name):
    return _adapter(host).parse_cards(fixture(name))


# --- engine fixes ---------------------------------------------------------------------------

def test_us_dollar_sign_is_usd():
    assert parse_price("US$ 695.000") == (Decimal("695000"), "USD")
    assert parse_price("US$695.000")[1] == "USD"


def test_query_pagination_replaces_the_counter_in_place_and_honours_first():
    a = _adapter("oppel.com.ar")
    pag = a.spec["enumeration"]["pagination"]
    idx = a.spec["enumeration"]["index_urls"][0]
    assert a._page_url(idx, pag, 1) == "https://oppel.com.ar" + idx            # page 1 = the URL as given
    p2 = a._page_url(idx, pag, 2)
    assert p2 == ("https://oppel.com.ar/propiedades?p=1&b=All&ope=V&tipo=All&a1=All&m=&hasta=&loc=All"
                  "&cal=All&cod=")                                             # zero-based, same position
    assert p2.count("p=1") == 1 and "p=0" not in p2                            # replaced, not appended


def test_query_pagination_appends_when_the_param_is_absent():
    a = _adapter("desimonegrillo.com.ar")
    pag = a.spec["enumeration"]["pagination"]
    idx = a.spec["enumeration"]["index_urls"][0]
    assert a._page_url(idx, pag, 2) == (
        "https://desimonegrillo.com.ar/propiedades.php?operacion%5B%5D=1&pageNum_propiedades=1")
    assert a._page_url(idx, pag, 3).endswith("pageNum_propiedades=2")


def test_page_path_pagination_goes_before_the_query_string():
    a = _adapter("aranalfe.com")
    pag = a.spec["enumeration"]["pagination"]
    idx = a.spec["enumeration"]["index_urls"][0]
    assert a._page_url(idx, pag, 2) == "https://aranalfe.com/propiedades/page/2/?operacion%5B%5D=1"
    plain = _adapter("achavalcornejo.com")
    assert plain._page_url("/propiedades/operacion/venta/", plain.spec["enumeration"]["pagination"], 3) == (
        "https://achavalcornejo.com/propiedades/operacion/venta/page/3/")


def test_detect_pagination_zero_based_counter():
    html = ('<a href="/p.php?pageNum_x=0">1</a><a href="/p.php?pageNum_x=1">2</a>'
            '<a href="/p.php?pageNum_x=2">3</a>')
    assert synth.detect_pagination(html, "/p.php") == {"type": "query", "param": "pageNum_x", "first": 0}
    # one-based "?page=2" is still the plain query type
    assert synth.detect_pagination('<a href="/x?page=2">2</a>', "/x") == {"type": "query", "param": "page"}
    # a lone "=1" is not enough to call it zero-based
    assert synth.detect_pagination('<a href="/x?pageNum_x=1">2</a>', "/x") == {"type": "none"}


def test_desimone_crawl_walks_zero_based_pages_until_a_page_repeats():
    page = fixture("desimonegrillo_venta.html")
    base = "https://desimonegrillo.com.ar/propiedades.php?operacion%5B%5D=1"
    client = FakeClient({base: page})                       # page 1 only; page 2 URL is a 404
    result = _adapter("desimonegrillo.com.ar", client).crawl()
    assert len(result.listings) == 20 and result.pages_fetched == 2
    assert client.calls[1].endswith("&pageNum_propiedades=1")


# --- Desimone Grillo ------------------------------------------------------------------------

def test_desimone_fields():
    cards = _cards("desimonegrillo.com.ar", "desimonegrillo_venta.html")
    assert len(cards) == 20 and len({c.publication_id for c in cards}) == 20
    c = cards[0]
    assert c.publication_id == "7970658"
    assert c.canonical_url == "https://desimonegrillo.com.ar/propiedades_detalle.php?id=7970658"
    assert c.operation_type == "sale"
    assert c.native_price == Decimal("10000") and c.native_currency == "USD"
    assert c.neighborhood == "Paternal" and c.address_block == "Camarones al 1400"
    assert c.total_m2 == Decimal("6.00") and c.surface_kind == "total"
    assert all(c.native_currency == "USD" for c in cards)
    assert all(c.has_core_fields() for c in cards)


# --- Oppel ----------------------------------------------------------------------------------

def test_oppel_fields():
    cards = _cards("oppel.com.ar", "oppel_venta.html")
    assert len(cards) == 14 and len({c.publication_id for c in cards}) == 14
    c = cards[1]
    assert c.canonical_url == "https://oppel.com.ar/cochera-en-venta-en-belgrano-ficha-OPL7253"
    assert c.property_type == "Cochera" and c.neighborhood == "Belgrano"
    assert c.address_block == "MOLDES al 2200 - Belgrano"
    assert c.native_price == Decimal("23000") and c.native_currency == "USD"
    assert c.total_m2 == Decimal("12.38")
    assert all(c.has_core_fields() and c.operation_type == "sale" for c in cards)


# --- Aranalfe -------------------------------------------------------------------------------

def test_aranalfe_fields():
    cards = _cards("aranalfe.com", "aranalfe_venta.html")
    assert len(cards) == 12
    c = cards[0]
    assert c.publication_id == "10338700"
    assert c.canonical_url == "https://aranalfe.com/propiedad/loyola-al-600/10338700"
    assert c.operation_type == "sale" and c.property_type == "Departamento"
    assert c.neighborhood == "Villa Crespo"  # the part after "Capital Federal,"
    assert c.address_block == "Loyola al 600"
    assert c.native_price == Decimal("330000") and c.native_currency == "USD"
    assert c.total_m2 == Decimal("124.00")
    assert all(c.has_core_fields() for c in cards)


# --- Achaval Cornejo ------------------------------------------------------------------------

def test_achaval_fields():
    cards = _cards("achavalcornejo.com", "achavalcornejo_venta.html")
    assert len(cards) == 24 and len({c.publication_id for c in cards}) == 24
    c = cards[0]
    assert c.publication_id == "11104100"
    assert c.canonical_url.startswith("https://achavalcornejo.com/propiedad/11104100-")
    assert c.operation_type == "sale"
    assert c.native_price == Decimal("225824") and c.native_currency == "USD"
    assert c.neighborhood == "Barracas"
    assert c.total_m2 == Decimal("83.49")
    assert all(c.has_core_fields() for c in cards)
    # The type comes from the hidden Tokko reference code ("ABU72027 AP11104100", "ALA10825973").
    types = [x.property_type for x in cards]
    assert types.count("Departamento") == 18 and types.count("Terreno") == 6 and "" not in types


@pytest.mark.parametrize("raw, kind", [("ABU72027 AP11104100", "Departamento"), ("ALA10825973", "Terreno"),
                                       ("ACC58403 LA10825688", "Terreno"), ("HO123456", "Casa"),
                                       ("XX123456", ""), ("", "")])
def test_tokko_type_code(raw, kind):
    from watcher.platforms.generic import _t_tokko_type_code
    assert _t_tokko_type_code(raw) == kind


# --- Beigel ---------------------------------------------------------------------------------

def test_beigel_fields():
    cards = _cards("beigel.com.ar", "beigel_comprar.html")
    assert len(cards) == 8
    c = cards[0]
    assert c.publication_id == "2525"
    assert c.canonical_url == "https://beigel.com.ar/inmueble/paraguay-2525-3-a-semipiso-3-amb-c-dependencia"
    assert c.neighborhood == "Recoleta" and c.address_block == "paraguay 2525"
    assert c.native_price == Decimal("259000") and c.native_currency == "USD"
    assert [x.property_type for x in cards] == ["Departamento", "Departamento", "Depto", "Local", "Departamento", "cochera", "Oficina", "Cochera"]
    assert c.rooms == 3
    assert all(c.has_core_fields() for c in cards)


def test_ladder_sites_have_hand_reviewed_specs():
    for host in ("desimonegrillo.com.ar", "oppel.com.ar", "aranalfe.com", "achavalcornejo.com", "beigel.com.ar"):
        spec = spec_for_host(host)
        assert spec and spec["enumeration"]["operation"] == "sale"
        assert "synthesized" not in spec  # reviewed by hand, origin MANUAL


# --- Issue #91: comma-thousands synth fix + Villanueva / Ashardjian ----------------------------

def test_synth_handles_comma_thousands_prices_and_picks_the_intl_transform():
    spec, score = synth.synthesize(fixture("villanueva_venta.html"),
                                   index_url="/propiedades.php?id_operacion=2",
                                   base_url="https://www.inmobiliariavillanueva.com")
    assert spec is not None and score.cards >= 30
    assert spec["fields"]["price"]["transform"] == "price_amount_intl"
    assert score.listings[0].native_price == Decimal("215000")  # not 215.000


def test_synth_keeps_ar_dot_thousands_transform():
    spec, _ = synth.synthesize(fixture("mandia_sale_p1.html"), base_url="https://x")
    assert spec["fields"]["price"]["transform"] == "price_amount"


def test_villanueva_fields():
    cards = _cards("inmobiliariavillanueva.com", "villanueva_venta.html")
    assert len(cards) == 31 and len({c.publication_id for c in cards}) == 31
    c = cards[0]
    assert c.publication_id == "780"
    assert c.canonical_url == "https://www.inmobiliariavillanueva.com/propiedad/780-av-alvarez-jonte-6000.html"
    assert c.operation_type == "sale" and c.property_type == "Casa"
    assert c.neighborhood == "Versalles" and c.address_block == "Av Alvarez Jonte 6000"
    assert c.native_price == Decimal("215000") and c.native_currency == "USD"
    consult = next(x for x in cards if x.publication_id == "490")
    assert consult.native_price is None  # "$ Consultar" is not a price
    assert all(c.has_core_fields() for c in cards)


def test_ashardjian_table_layout_fields():
    cards = _cards("ashardjian.com.ar", "ashardjian_ventacasa.html")
    assert len(cards) == 3  # spacer cells without a listing link are skipped
    c = cards[0]
    assert c.publication_id == "20136"
    assert c.canonical_url == "https://ashardjian.com.ar/detalle.php?ID=20136&t=1"
    assert c.property_type == "Casa" and c.neighborhood == "Palermo"
    assert c.address_block == "JULIAN ALVAREZ al 2700"
    assert c.native_price == Decimal("390000") and c.native_currency == "USD"
    assert c.covered_m2 == Decimal("80") and c.surface_kind == "covered" and c.rooms == 2


def test_ashardjian_apartment_page_has_41_unique_listings():
    cards = _cards("ashardjian.com.ar", "ashardjian_ventadeptos.html")
    assert len(cards) == 41 and len({c.publication_id for c in cards}) == 41
    assert all(c.property_type == "Departamento" and c.native_currency == "USD" for c in cards)
    assert cards[0].native_price == Decimal("265000")


def test_lopez_magnolio_search_results_fields():
    cards = _cards("lopezmagnolio.com", "lopezmagnolio_venta.html")
    assert len(cards) == 15 and len({c.publication_id for c in cards}) == 15
    c = cards[0]
    assert c.publication_id == "hz-19316" and c.operation_type == "sale"
    assert c.property_type == "Departamento"
    assert c.native_price == Decimal("208000") and c.native_currency == "USD"  # "USD208,000": comma-thousands
    assert c.neighborhood == "Parque Chacabuco"
    assert c.total_m2 == Decimal("105") and c.rooms == 3
    assert next(x for x in cards if x.publication_id == "hz-18914").neighborhood == "Villa Ortúzar"
    assert all(c.has_core_fields() for c in cards)


def test_lopez_magnolio_pagination_keeps_the_filter_after_the_page_segment():
    a = _adapter("lopezmagnolio.com")
    idx = a.spec["enumeration"]["index_urls"][0]
    assert idx == "/search-results/?status%5B%5D=venta"
    assert a._page_url(idx, a.spec["enumeration"]["pagination"], 3) == (
        "https://lopezmagnolio.com/search-results/page/3/?status%5B%5D=venta")


def test_ashardjian_otros_pages_use_the_tipo_parameter():
    urls = spec_for_host("ashardjian.com.ar")["enumeration"]["index_urls"]
    assert "/ventaotros.php" not in urls                      # that page is only a type picker
    assert "/ventaotros.php?tipo=3" in urls and len(urls) == 12


# --- multi-category sites: an empty category is not a breakage -------------------------------

def _two_index_adapter(allow):
    spec = {
        "source_type": "selectors",
        "enumeration": {"mode": "index_pages", "index_urls": ["/a", "/b"], "operation": "sale",
                        "pagination": {"type": "none"}, "allow_empty_indexes": allow},
        "card_selector": "div.c",
        "fields": {"publication_id": {"source": "card_attr", "attr": "data-id"},
                   "canonical_url": {"source": "card_attr", "attr": "data-url"}},
    }
    full = "<html><body>" + "<p>x</p>" * 1500 + '<div class="c" data-id="1" data-url="/p/1"></div></body></html>'
    empty = "<html><body>" + "<p>no results</p>" * 1500 + "</body></html>"
    client = FakeClient({"https://m.example/a": empty, "https://m.example/b": full})
    return GenericConfigAdapter(SimpleNamespace(base_url="https://m.example", platform="other"), client, spec=spec)


def test_empty_category_is_an_anomaly_by_default():
    result = _two_index_adapter(False).crawl()
    assert result.anomaly and not result.complete


def test_empty_category_is_tolerated_when_the_spec_allows_it():
    result = _two_index_adapter(True).crawl()
    assert not result.anomaly and result.complete
    assert [c.publication_id for c in result.listings] == ["1"]


def test_every_category_empty_is_still_an_anomaly_even_when_allowed():
    a = _two_index_adapter(True)
    a.client = FakeClient({"https://m.example/a": "<html>" + "<p>none</p>" * 1500 + "</html>",
                           "https://m.example/b": "<html>" + "<p>none</p>" * 1500 + "</html>"})
    result = a.crawl()
    assert result.anomaly and not result.complete


# --- Issue #94: embedded JSON ("structured") source ------------------------------------------

def _json_adapter(items_json, path="props.items", selector='script[data-page="app"]'):
    spec = {
        "source_type": "structured",
        "enumeration": {"mode": "index_pages", "index_urls": ["/x"], "operation": "sale",
                        "pagination": {"type": "none"}},
        "json": {"selector": selector, "path": path},
        "fields": {
            "publication_id": {"source": "json", "key": "id"},
            "canonical_url": {"source": "json", "key": "meta.url", "absolute_url": True},
            "price": {"source": "json", "key": "price", "transform": "price_amount"},
            "currency": {"source": "json", "key": "cur", "transform": "currency"},
        },
    }
    html = f'<html><body><script data-page="app" type="application/json">{items_json}</script></body></html>'
    return GenericConfigAdapter(SimpleNamespace(base_url="https://j.example", platform="other"), None,
                                spec=spec), html


def test_embedded_json_reads_dotted_keys_and_ignores_non_dict_items():
    a, html = _json_adapter('{"props": {"items": [{"id": 7, "meta": {"url": "/p/7"}, "price": "1.500", '
                            '"cur": "USD"}, "junk", {"meta": {"url": "/p/8"}}]}}')
    cards = a.parse_cards(html)
    assert [c.publication_id for c in cards] == ["7"]      # item without an id is skipped
    assert cards[0].canonical_url == "https://j.example/p/7"
    assert cards[0].native_price == Decimal("1500") and cards[0].native_currency == "USD"


def test_embedded_json_missing_or_broken_script_yields_no_cards():
    a, _ = _json_adapter("{}")
    assert a.parse_cards("<html><body>no script here</body></html>") == []
    assert a.parse_cards('<script data-page="app" type="application/json">{not json</script>') == []
    assert a.parse_cards('<script data-page="app" type="application/json">{"props": {"items": 5}}</script>') == []


# --- Issue #101: an empty page in the middle is not the end of the catalog ---------------------

_PAD = "<p>padding</p>" * 600  # a "substantial" body (> 5 KB)


def _page(*ids):
    cards = "".join(f'<div class="c" data-id="{i}" data-url="/p/{i}"></div>' for i in ids)
    return f"<html><body>{_PAD}{cards}</body></html>"


class _ScriptedClient:
    """Serves a list of responses per URL, in order (the last one repeats); anything else is a 404."""

    def __init__(self, script):
        self.script = {u: list(v) for u, v in script.items()}
        self.calls = []

    def get(self, url):
        self.calls.append(url)
        queue = self.script.get(url)
        if not queue:
            return FakeResponse("", status_code=404)
        body = queue.pop(0) if len(queue) > 1 else queue[0]
        return FakeResponse(body)


def _paged(client):
    spec = {
        "source_type": "selectors",
        "enumeration": {"mode": "index_pages", "index_urls": ["/x"], "operation": "sale",
                        "pagination": {"type": "query", "param": "page"}},
        "card_selector": "div.c",
        "fields": {"publication_id": {"source": "card_attr", "attr": "data-id"},
                   "canonical_url": {"source": "card_attr", "attr": "data-url"}},
    }
    return GenericConfigAdapter(SimpleNamespace(base_url="https://h.example", platform="other"), client, spec=spec)


U = "https://h.example/x"


def test_transient_empty_page_recovers_on_retry():
    client = _ScriptedClient({U: [_page(1, 2)], U + "?page=2": [_page(), _page(3, 4)]})
    result = _paged(client).crawl()
    assert [c.publication_id for c in result.listings] == ["1", "2", "3", "4"]
    assert result.complete and not result.anomaly


def test_hole_between_pages_continues_but_is_not_complete():
    client = _ScriptedClient({U: [_page(1)], U + "?page=2": [_page(2)], U + "?page=3": [_page()],
                              U + "?page=4": [_page(4)]})
    result = _paged(client).crawl()
    assert [c.publication_id for c in result.listings] == ["1", "2", "4"]
    assert not result.complete and "page 3" in result.note        # page 3's listings were never seen


def test_two_empty_pages_are_the_real_end_and_stay_complete():
    client = _ScriptedClient({U: [_page(1)], U + "?page=2": [_page(2)], U + "?page=3": [_page()],
                              U + "?page=4": [_page()]})
    result = _paged(client).crawl()
    assert [c.publication_id for c in result.listings] == ["1", "2"]
    assert result.complete


def test_a_404_ending_costs_no_extra_requests():
    client = _ScriptedClient({U: [_page(1)], U + "?page=2": [_page(2)]})
    result = _paged(client).crawl()
    assert result.complete and len(client.calls) == 3             # page 1, 2 and the 404 for 3


def test_small_empty_page_ends_without_retry_or_lookahead():
    client = _ScriptedClient({U: [_page(1)], U + "?page=2": ["<html><body>no more</body></html>"]})
    result = _paged(client).crawl()
    assert result.complete and len(client.calls) == 2


# --- a page the site would not serve is no end of the catalog (Issue #398) ------------------

@pytest.mark.parametrize("status", [202, 403, 429, 500, 503])
def test_non_200_mid_catalog_is_not_a_complete_enumeration(status):
    base = "https://desimonegrillo.com.ar/propiedades.php?operacion%5B%5D=1"
    page2 = base + "&pageNum_propiedades=1"
    client = FakeClient({base: fixture("desimonegrillo_venta.html"), page2: FakeResponse("", status_code=status)})
    result = _adapter("desimonegrillo.com.ar", client).crawl()
    assert len(result.listings) == 20
    assert not result.complete                        # listings past page 1 unseen: never delist
    assert f"page 2 -> HTTP {status}" in result.note


@pytest.mark.parametrize("status", [400, 404, 410])
def test_missing_page_past_the_end_still_ends_the_catalog(status):
    base = "https://desimonegrillo.com.ar/propiedades.php?operacion%5B%5D=1"
    page2 = base + "&pageNum_propiedades=1"
    client = FakeClient({base: fixture("desimonegrillo_venta.html"), page2: FakeResponse("", status_code=status)})
    result = _adapter("desimonegrillo.com.ar", client).crawl()
    assert result.complete and len(result.listings) == 20


def test_desimone_reads_the_type_from_the_detail_heading_when_the_card_has_none():
    # Issue #395: "3 amb Primer piso a refaccionar..." titles name no type; the detail <h1> does.
    base = "https://desimonegrillo.com.ar"
    client = FakeClient({
        f"{base}/propiedades.php?operacion%5B%5D=1": fixture("desimonegrillo_venta.html"),
        f"{base}/propiedades_detalle.php?id=7970658": fixture("desimonegrillo_detalle_cochera.html"),
        f"{base}/propiedades_detalle.php?id=7959699": fixture("desimonegrillo_detalle_depto.html"),
    })
    result = _adapter("desimonegrillo.com.ar", client).crawl()
    by_id = {pl.publication_id: pl for pl in result.listings}
    assert by_id["7970658"].property_type == "Cochera"
    assert by_id["7959699"].property_type == "Departamento"
    assert by_id["7985195"].property_type == ""                       # its detail page was a 404
    details = [u for u in client.calls if "detalle" in u]
    assert len(details) == 3                                          # only the three untyped cards


@pytest.mark.parametrize("host", ["achavalcornejo.com", "aranalfe.com", "brick.com.ar",
                                  "donofrioprop.com.ar", "desimonegrillo.com.ar"])
def test_stored_catalog_enriches_only_missing_types_on_complete_same_origin_pages(host):
    from watcher.platforms.base import CrawlResult
    from watcher.services.run_quality import assess

    base = f"https://{host}"
    spec = spec_for_host("achavalcornejo.com")
    spec.pop("detail_fetch", None)
    client = FakeClient({base + "/unit": "<body><p>Tipo de inmueble: <b>Oficina</b></p></body>"})
    adapter = GenericConfigAdapter(SimpleNamespace(base_url=base, platform="other"), client, spec=spec)
    rows = adapter.parse_cards(fixture("achavalcornejo_venta.html"))
    identities = [row.publication_id for row in rows]
    rows[0].property_type = ""
    rows[0].canonical_url = base + "/unit"
    result = CrawlResult(listings=rows)
    adapter.refresh_details(result)
    assert not client.calls and assess(rows).verdict == "suspect"
    result.complete = True
    adapter.refresh_details(result)
    assert client.calls == [base + "/unit"]
    assert rows[0].property_type == "Oficina" and assess(rows).verdict == "ok"
    assert identities == [row.publication_id for row in rows]
    assert "detail_fetch" not in spec
    rows[0].property_type = ""
    rows[0].canonical_url = "https://other.invalid/unit"
    adapter.refresh_details(result)
    assert client.calls == [base + "/unit"]


@pytest.mark.parametrize(("body", "expected"), [
    ("<h1>Casa en venta</h1>", "Casa"),
    ("<h1>Casa o PH</h1>", ""),
    ("<h1>Oficina</h1><p>Tipo de propiedad: Casa</p>", ""),
    ("<p>Ver departamentos similares</p>", ""),
    ("<p>Tipo de unidad: Desconocido</p>", ""),
    ("<p>Tipo de propiedad: Casa o PH</p>", ""),
])
def test_detail_type_requires_clear_evidence(body, expected):
    from selectolax.lexbor import LexborHTMLParser as HTMLParser

    from watcher.platforms.generic import _detail_type

    assert _detail_type(HTMLParser(body).body) == expected
