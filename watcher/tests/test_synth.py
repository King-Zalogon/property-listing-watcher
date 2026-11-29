"""Config synthesizer for unknown sites (onboarding/synth.py) + its wiring
into triage. The evaluation over saved pages is a regression guard: a change
to the heuristics must keep every known page at full recall and prices."""
import pytest

from watcher.models import Platform, RosterCandidate, Site, SiteConfig
from watcher.onboarding import synth
from watcher.onboarding.eval import evaluate

from .conftest import FakeResponse, fixture

ISSUE_112_PAGES = {
    "marcolini_resultados_venta.html", "ashardjian_ventacasa.html", "ashardjian_ventadeptos.html",
    "lopezmagnolio_venta.html", "desimonegrillo_venta.html", "oppel_venta.html",
}


def test_synthesizer_matches_every_known_adapter():
    for row in evaluate():
        assert row.recall == 1.0, f"{row.page}: found {row.found} of {row.truth}"
        assert row.price_agree == 1.0, f"{row.page}: prices disagree"
        if row.page in ISSUE_112_PAGES:
            assert row.found == row.truth, f"{row.page}: found {row.found}, expected exactly {row.truth}"


def test_synthesizer_finds_surfaces_where_the_card_shows_them():
    m2 = {row.page: row.m2 for row in evaluate()}
    assert m2["venta_page1.html"] == 1.0
    assert m2["mandia_sale_p1.html"] == 1.0
    assert m2["elite_venta.html"] >= 0.9
    assert m2["ashardjian_ventacasa.html"] == 1.0
    assert m2["desimonegrillo_venta.html"] >= 0.9


def test_synthesizer_reads_embedded_inertia_json_without_running_it():
    from watcher.onboarding.eval import INDEX_URLS

    spec, score = synth.synthesize(
        fixture("marcolini_resultados_venta.html"),
        index_url=INDEX_URLS["marcolini_resultados_venta.html"],
        base_url="https://marcoliniprop.com",
    )
    assert spec["source_type"] == "structured"
    assert spec["json"] == {"selector": 'script[data-page="app"]', "path": "props.propiedades.data"}
    assert spec["enumeration"]["index_urls"] == ["/resultados-de-busqueda?operacion=venta"]
    assert spec["enumeration"]["pagination"] == {"type": "query", "param": "page"}
    assert len(score.listings) == 9 and all(pl.native_price is not None for pl in score.listings)


@pytest.mark.parametrize("page", sorted(ISSUE_112_PAGES))
def test_synthesizer_keeps_the_reviewed_sale_catalog_url(page):
    from watcher.onboarding.eval import INDEX_URLS

    row = next(row for row in evaluate() if row.page == page)
    assert row.spec["enumeration"]["index_urls"] == [INDEX_URLS[page]]


def test_nothing_proposed_for_a_page_without_listings():
    spec, score = synth.synthesize("<html><body><p>Contact us: $ 5.000</p></body></html>")
    assert spec is None and not score.usable


@pytest.mark.parametrize("href, expected", [
    ("/propiedades?page=2", {"type": "query", "param": "page"}),
    ("/venta/?pagina=2&x=1", {"type": "query", "param": "pagina"}),
    ("/venta/page/2/", {"type": "page_path", "pattern": "page/{n}/"}),
    ("/contacto", {"type": "none"}),
])
def test_detect_pagination(href, expected):
    assert synth.detect_pagination(f'<a href="{href}">next</a>', "/venta/") == expected


def test_listing_id_pattern_avoids_street_numbers():
    hrefs = ["/p/5873112-Depto-Monroe-al-5100", "/p/5873999-Depto-Monroe-al-5100",
             "/p/6000001-PH-Bauness-al-2300"]
    pattern = synth._best_id_regex(hrefs)
    import re
    assert [re.search(pattern, h).group(1) for h in hrefs] == ["5873112", "5873999", "6000001"]


def test_catalog_links_prefer_sale_pages():
    html = ('<a href="/contacto">Contacto</a><a href="/propiedades/venta">Comprar</a>'
            '<a href="https://other.com/venta">x</a><a href="/propiedades">Propiedades</a>')
    links = synth.catalog_links(html, "https://agency.com.ar")
    assert links[0] == "https://agency.com.ar/propiedades/venta"
    assert all("other.com" not in u for u in links)


# -- wiring: an unknown site becomes a reviewable candidate --------------------------

class _Fetcher:
    """Serves a Pixel page as if it were an unknown agency's homepage."""

    user_agent = "PropertyWatcher-test"

    def __init__(self, routes):
        self.routes = routes

    def get(self, url, headers=None, check_robots=True, redirect_guard=None):
        body = self.routes.get(url.rstrip("/"))
        return FakeResponse(body) if body is not None else FakeResponse("", status_code=404)

    def close(self):
        pass


@pytest.fixture
def unknown_site(monkeypatch):
    from watcher.services import roster_triage
    monkeypatch.setattr(roster_triage, "detect_platform", lambda html: Platform.OTHER)
    return _Fetcher({"https://nueva.com.ar": fixture("mandia_sale_p1.html")})


@pytest.mark.django_db
def test_unknown_site_gets_a_generated_config_for_review(unknown_site):
    from watcher.services.roster_triage import triage_url
    o = triage_url("https://nueva.com.ar", unknown_site)
    assert o.bucket == "needs_review"
    assert o.listing_count == 9
    assert o.spec and o.spec["synthesized"] is True
    assert "auto-generated scraper config" in o.reason


@pytest.mark.django_db
def test_approving_it_onboards_with_an_induced_config(unknown_site, monkeypatch):
    from watcher.services import roster_triage
    monkeypatch.setattr(roster_triage, "build_fetcher", lambda: unknown_site)
    cand = RosterCandidate.objects.create(url="https://nueva.com.ar", status=RosterCandidate.Status.NEEDS_REVIEW)
    ok, msg = roster_triage.approve_candidate(cand)
    assert ok, msg
    site = Site.objects.get()
    assert site.enabled is True
    assert site.config.selector_origin == SiteConfig.Origin.INDUCED


def test_generic_crawl_stops_when_pages_repeat():
    from types import SimpleNamespace

    from watcher.platforms.generic import GenericConfigAdapter
    spec, _ = synth.synthesize(fixture("mandia_sale_p1.html"), base_url="https://x")
    spec["enumeration"]["pagination"] = {"type": "query", "param": "page"}   # ignored by the "site"
    calls = []

    class Same:
        def get(self, url):
            calls.append(url)
            return FakeResponse(fixture("mandia_sale_p1.html"))

    result = GenericConfigAdapter(SimpleNamespace(base_url="https://x", platform="other"), Same(), spec=spec).crawl()
    assert len(calls) == 2                      # page 1, then page 2 added nothing new -> stop
    assert len(result.listings) == 9 and result.complete


@pytest.mark.parametrize("html, expected", [
    ('<link rel="next" href="/venta/?pag=2">', {"type": "query", "param": "pag"}),
    ('<a rel="next" href="/venta/?page=3">x</a>', {"type": "query", "param": "page"}),
    ('<a href="/venta/page/3/">Siguiente</a>', {"type": "page_path", "pattern": "page/{n}/"}),
    ('<a href="/venta/?pagina=3">Siguiente &raquo;</a>', {"type": "query", "param": "pagina"}),
    ('<a href="/venta/?tipo=2&op=1&page=3&order=asc">Siguiente</a>', {"type": "query", "param": "page"}),
    ('<a href="/venta/?zp=3&sp=4">Siguiente</a>', {"type": "none"}),
    ('<a href="/venta/?page=3">3</a>', {"type": "none"}),
])
def test_detect_pagination_from_next_links_on_later_pages(html, expected):
    assert synth.detect_pagination(html, "/venta/") == expected


def test_synthesizer_reads_schema_org_json_ld_item_list():
    """A catalog whose cards are rendered by JS but whose listings sit in a schema.org ItemList
    (``application/ld+json``, nested ``item.offers.price``) is read as structured data."""
    html = fixture("jsonld_itemlist_venta.html")
    spec, score = synth.synthesize(html, index_url="/propiedades-en-venta", base_url="https://ld-agency.example")
    assert spec is not None and spec["source_type"] == "structured"
    assert spec["json"]["selector"] == 'script[type="application/ld+json"]'
    assert spec["json"]["path"] == "itemListElement"
    assert spec["enumeration"]["pagination"] == {"type": "query", "param": "page"}
    assert len(score.listings) == 6
    prices = sorted(float(pl.native_price) for pl in score.listings)
    assert prices[0] == 98000 and 210000.5 in prices
    assert {pl.native_currency for pl in score.listings} == {"USD"}
    assert all(pl.canonical_url.startswith("https://ld-agency.example/propiedad/") for pl in score.listings)
    assert sorted(pl.rooms for pl in score.listings) == [1, 2, 3, 3, 4, 5]
