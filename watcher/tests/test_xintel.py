"""Offline tests for XintelAdapter, against a real (recon-captured, trimmed)
API response -- Prompt #13. Bonillo's raw response also carries agent PII
(DNI, phone, email, WhatsApp) and internal CRM fields; several tests assert
those never leak into a ParsedListing, on purpose."""
import json
from decimal import Decimal
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from watcher.models import Currency, Operation, Platform
from watcher.platforms.xintel import XintelAdapter

from .conftest import fixture

BONILLO_BASE = "https://bonillopropiedades.com.ar"


def _site():
    return SimpleNamespace(
        base_url=BONILLO_BASE, platform=Platform.XINTEL,
        site_config={"inm": "BNP", "apiK": "GISLZIE80MFU0EWGQANCKWHUX"},
    )


class FakeResp:
    def __init__(self, text="", status_code=200):
        self.text = text
        self.status_code = status_code


class FakeXintelFetcher:
    """Parses the `page` query param out of the URL rather than matching the
    whole string, since urlencode's param order isn't a contract worth
    depending on in a test."""

    def __init__(self, pages, robots_body=""):
        self.pages = pages  # {page_num: (body_str, status)}
        self.robots_body = robots_body
        self.user_agent = "PropertyWatcher/test"
        self.calls = []

    def get(self, url, headers=None, check_robots=True, redirect_guard=None):
        self.calls.append(url)
        if url.endswith("robots.txt"):
            return FakeResp(self.robots_body, 200)
        page = int(parse_qs(urlparse(url).query).get("page", ["0"])[0])
        body, status = self.pages.get(page, ("", 404))
        return FakeResp(body, status)


class FakeClientWrapper:
    """Stands in for SiteClient -- XintelAdapter only touches .fetcher."""

    def __init__(self, fetcher):
        self.fetcher = fetcher


def _adapter(pages, robots_body=""):
    fetcher = FakeXintelFetcher(pages, robots_body=robots_body)
    return XintelAdapter(_site(), FakeClientWrapper(fetcher)), fetcher


# --- parse_cards: field mapping against the real captured response ----------

def _cards():
    adapter, _ = _adapter({})
    return adapter.parse_cards(fixture("xintel_bonillo_page0.json"))


def test_parses_all_three_real_listings():
    cards = _cards()
    assert len(cards) == 3
    assert {c.publication_id for c in cards} == {"4537", "4387", "2847"}


def test_villa_urquiza_departamento_fields():
    by_id = {c.publication_id: c for c in _cards()}
    c = by_id["4387"]
    assert c.canonical_url == BONILLO_BASE + "/departamento-en-venta-en-villa-urquiza-ficha-bnp4387"
    assert c.operation_type == Operation.SALE
    assert c.property_type == "Departamento"
    assert c.neighborhood == "Villa Urquiza"
    assert c.address_block == "CERETTI al 2100 12\xba B"
    assert c.native_price == Decimal("690000")
    assert c.native_currency == Currency.USD
    # in_cub=179.70 present -> covered wins, matching Observation.match_m2's
    # own covered-first priority.
    assert c.covered_m2 == Decimal("179.70")
    assert c.total_m2 == Decimal("191.40")  # in_sto ("Superficie" on the site itself)
    assert c.surface_kind == "covered"
    assert c.rooms == 4  # cantidad_dormitorios
    assert c.availability == "available"  # in_esi == "N"
    assert c.has_core_fields()


def test_consultar_price_is_null_not_backend_value():
    # precio="Consultar" on the display side -- must NOT fall back to the
    # underlying venta_precio ("3500000"), matching the RealHomes precedent:
    # respect the agency's choice not to publish a price.
    by_id = {c.publication_id: c for c in _cards()}
    c = by_id["2847"]
    assert c.native_price is None
    assert c.native_currency == Currency.USD  # currency alone is still known
    assert c.has_core_fields()  # publication_id/canonical_url/operation still present


def test_no_agent_pii_anywhere_in_parsed_output():
    raw = fixture("xintel_bonillo_page0.json")
    assert "pe_dni" in raw and "pe_tel" in raw  # sanity: the fixture really has PII fields
    for c in _cards():
        values = [c.publication_id, c.canonical_url, c.operation_type, c.property_type,
                  c.neighborhood, c.address_block, c.native_currency, c.surface_kind]
        blob = " ".join(str(v) for v in values if v)
        assert "@" not in blob  # no email leaked into any stored field
        assert "5491" not in blob  # no phone number leaked (AR mobile prefix)


# --- surface fallback logic (land-only edge case, hand-constructed) --------

def test_land_only_listing_falls_back_to_surface_kind_land():
    adapter, _ = _adapter({})
    raw = {
        "in_fic": "9001", "amigable": "lote-en-venta-en-saavedra-ficha-bnp9001",
        "operacion": "Venta", "tipo": "Lote", "in_bar": "Saavedra",
        "direccion_completa": "AVENIDA CRAMER al 1", "precio": "U$S 200.000",
        "venta_precio": "200000", "venta_moneda": "U$S",
        "in_cub": "0.00", "in_sto": "0.00", "in_sul": "300.00",
        "cantidad_dormitorios": "", "in_esi": "N",
    }
    pl = adapter._build_listing(raw)
    assert pl.covered_m2 is None
    assert pl.total_m2 == Decimal("300.00")
    assert pl.surface_kind == "land"
    assert pl.rooms is None  # "" -> missing, not 0


def test_zero_bedrooms_is_a_real_value_not_missing():
    adapter, _ = _adapter({})
    raw = {
        "in_fic": "9002", "amigable": "local-en-venta-ficha-bnp9002",
        "operacion": "Venta", "tipo": "Local", "in_bar": "Belgrano",
        "direccion_completa": "AVENIDA CABILDO al 100", "precio": "U$S 100.000",
        "venta_precio": "100000", "venta_moneda": "U$S",
        "in_cub": "50.00", "in_sto": "50.00", "in_sul": "0.00",
        "cantidad_dormitorios": "0", "in_esi": "N",
    }
    pl = adapter._build_listing(raw)
    assert pl.rooms == 0


def test_availability_mapping():
    adapter, _ = _adapter({})
    base = dict(
        in_fic="1", amigable="x-ficha-bnp1", operacion="Venta", tipo="Casa",
        in_bar="Belgrano", direccion_completa="X al 1", precio="U$S 1",
        venta_precio="1", venta_moneda="U$S", in_cub="1", in_sto="1", in_sul="0",
        cantidad_dormitorios="1",
    )
    for code, expected in (("N", "available"), ("V", "sold"), ("A", "sold"),
                            ("S", "sold"), ("R", "reserved"), ("?", "available")):
        pl = adapter._build_listing({**base, "in_esi": code})
        assert pl.availability == expected, code


def test_missing_publication_id_or_slug_is_skipped():
    adapter, _ = _adapter({})
    base = dict(operacion="Venta", tipo="Casa", in_bar="Belgrano",
                direccion_completa="X al 1", precio="U$S 1", venta_precio="1",
                venta_moneda="U$S", in_cub="1", in_sto="1", in_sul="0",
                cantidad_dormitorios="1", in_esi="N")
    assert adapter._build_listing({**base, "in_fic": "", "amigable": "x"}) is None
    assert adapter._build_listing({**base, "in_fic": "1", "amigable": ""}) is None


# --- crawl(): pagination, robots, breakage --------------------------------

def _page_response(fichas, cantidad_fichas, ficha_por_pagina=20):
    return json.dumps({
        "resultado": {
            "fichas": fichas,
            "datos": {"cantidadFichas": cantidad_fichas, "fichasPorPaginaReal": ficha_por_pagina},
        }
    })


def test_crawl_stops_on_first_empty_page_and_marks_complete():
    # cantidadFichas (3) is reached the moment page 0's 3 fichas are collected,
    # so crawl() stops right there -- it never needs to probe page 1 to learn
    # that (page 1 here is unreachable dead weight, kept only to prove that).
    page0_fichas = json.loads(fixture("xintel_bonillo_page0.json"))["resultado"]["fichas"]
    pages = {
        0: (_page_response(page0_fichas, cantidad_fichas=3), 200),
        1: (_page_response([], cantidad_fichas=3), 200),
    }
    adapter, fetcher = _adapter(pages)
    result = adapter.crawl()
    assert result.complete is True
    assert result.anomaly is False
    assert len(result.listings) == 3
    assert result.pages_fetched == 1
    # rate discipline is delegated entirely to the shared Fetcher's own
    # throttle (not reimplemented here) -- confirm the call went through
    # the same fetcher instance the adapter was given.
    assert len(fetcher.calls) >= 1


def test_crawl_stops_before_reaching_expected_count_avoiding_boundary_page():
    # Confirmed live against the real Bonillo API (Prompt #13): past the last
    # real page, it does NOT reliably return a clean empty {"resultado":
    # {"fichas": []}} -- it can return a differently-shaped body instead.
    # 3 fichas across pages 0-1 with cantidadFichas=3 must stop right after
    # page 1 (matching the count) rather than ever fetching a page 2 that
    # would 500/malform.
    page0_fichas = json.loads(fixture("xintel_bonillo_page0.json"))["resultado"]["fichas"][:2]
    page1_fichas = json.loads(fixture("xintel_bonillo_page0.json"))["resultado"]["fichas"][2:3]
    pages = {
        0: (_page_response(page0_fichas, cantidad_fichas=3), 200),
        1: (_page_response(page1_fichas, cantidad_fichas=3), 200),
        2: ("not json at all -- simulates the real past-the-end behavior", 200),
    }
    adapter, fetcher = _adapter(pages)
    result = adapter.crawl()
    assert result.complete is True
    assert result.anomaly is False
    assert len(result.listings) == 3
    assert result.pages_fetched == 2  # never touched the malformed page 2


def test_crawl_malformed_page_after_expected_count_still_reached_is_complete_not_anomaly():
    # Defensive fallback: if dedup ever makes the running count lag behind
    # cantidadFichas by one page, a malformed page beyond that point is still
    # treated as "past the end", not breakage.
    page0_fichas = json.loads(fixture("xintel_bonillo_page0.json"))["resultado"]["fichas"]
    pages = {
        0: (_page_response(page0_fichas, cantidad_fichas=2), 200),  # claims fewer than returned
        1: ("not json at all", 200),
    }
    adapter, _ = _adapter(pages)
    result = adapter.crawl()
    assert result.complete is True
    assert result.anomaly is False


def test_crawl_legitimately_zero_listings_is_not_an_anomaly():
    pages = {0: (_page_response([], cantidad_fichas=0), 200)}
    adapter, _ = _adapter(pages)
    result = adapter.crawl()
    assert result.complete is True
    assert result.anomaly is False
    assert result.listings == []


def test_crawl_page0_claims_listings_but_returns_none_is_an_anomaly():
    pages = {0: (_page_response([], cantidad_fichas=325), 200)}
    adapter, _ = _adapter(pages)
    result = adapter.crawl()
    assert result.anomaly is True
    assert "325" in result.note


def test_crawl_malformed_response_shape_is_an_anomaly():
    pages = {0: ('{"unexpected": "shape"}', 200)}
    adapter, _ = _adapter(pages)
    result = adapter.crawl()
    assert result.anomaly is True


def test_crawl_http_error_is_incomplete_not_anomaly():
    pages = {0: ("", 500)}
    adapter, _ = _adapter(pages)
    result = adapter.crawl()
    assert result.anomaly is False
    assert result.complete is False
    assert "500" in result.note


def test_crawl_respects_xintel_specific_robots_disallow():
    import pytest

    from watcher.fetch.fetcher import RobotsDisallowed
    pages = {0: (_page_response([], cantidad_fichas=0), 200)}
    adapter, _ = _adapter(pages, robots_body="User-agent: *\nDisallow: /\n")
    with pytest.raises(RobotsDisallowed):
        adapter.crawl()


def test_dedupes_across_pages():
    dup = json.loads(fixture("xintel_bonillo_page0.json"))["resultado"]["fichas"][:1]
    pages = {
        0: (_page_response(dup, cantidad_fichas=2), 200),
        1: (_page_response(dup, cantidad_fichas=2), 200),  # same listing again
        2: (_page_response([], cantidad_fichas=2), 200),
    }
    adapter, _ = _adapter(pages)
    result = adapter.crawl()
    assert len(result.listings) == 1
    assert result.complete is False  # one unique listing of two expected cannot prove absence
