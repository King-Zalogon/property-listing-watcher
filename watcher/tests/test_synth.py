"""Config synthesizer for unknown sites (onboarding/synth.py) + its wiring
into triage. The evaluation over saved pages is a regression guard: a change
to the heuristics must keep every known page at full recall and prices."""
from types import SimpleNamespace

import pytest

from watcher.models import Platform, RosterCandidate, Site, SiteConfig
from watcher.onboarding import synth
from watcher.onboarding.eval import agreement, evaluate

from .conftest import FakeResponse, fixture

ISSUE_112_PAGES = {
    "marcolini_resultados_venta.html", "ashardjian_ventacasa.html", "ashardjian_ventadeptos.html",
    "lopezmagnolio_venta.html", "desimonegrillo_venta.html", "oppel_venta.html",
}


def test_synthesizer_matches_every_known_adapter():
    for row in evaluate():
        assert row.precision == 1.0, f"{row.page}: unexpected publications"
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
    assert len(result.listings) == 9 and not result.complete  # duplicate pages cannot prove absence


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


# -- sitemap.xml discovery -----------------------------------------------------------

class _SitemapClient:
    def __init__(self, routes, robots_body=""):
        from watcher.fetch.robots import RobotsPolicy
        self.robots = RobotsPolicy(robots_body, "PropertyWatcher-test")
        self.routes, self.calls = routes, []

    def get(self, url):
        self.calls.append(url)
        body = self.routes.get(url)
        return FakeResponse(body) if body is not None else FakeResponse("", status_code=404)


def test_parse_sitemap_index_and_urlset():
    kind, locs = synth.parse_sitemap(fixture("sitemap_index.xml"))
    assert kind == "index" and len(locs) == 3
    kind, locs = synth.parse_sitemap(fixture("sitemap_urlset.xml"))
    assert kind == "urlset" and "https://agency.example/propiedades/venta" in locs


def test_robots_sitemap_lines():
    from watcher.fetch.robots import RobotsPolicy
    policy = RobotsPolicy(fixture("sitemap_robots.txt"), "PropertyWatcher-test")
    assert policy.sitemaps == ["https://agency.example/sitemap_index.xml", "https://other.example/sitemap.xml"]


def test_sitemap_catalog_urls_follow_robots_index_and_filter_sales():
    client = _SitemapClient({
        "https://agency.example/sitemap_index.xml": fixture("sitemap_index.xml"),
        "https://agency.example/sitemap-propiedades.xml": fixture("sitemap_urlset.xml"),
    }, robots_body=fixture("sitemap_robots.txt"))
    urls = synth.sitemap_catalog_urls(client, "https://agency.example")
    assert urls[0] == "https://agency.example/propiedades/venta"
    assert "https://agency.example/venta" in urls          # parent of the venta fichas
    assert not any("alquiler" in u or "blog" in u or "elsewhere" in u for u in urls)
    assert "https://agency.example/sitemap-blog.xml" not in client.calls      # noise skipped
    assert all("elsewhere" not in u and "other.example" not in u for u in client.calls)


def test_sitemap_falls_back_to_default_path_and_is_bounded():
    many = "".join(f"<url><loc>https://a.example/venta/depto-{i}0000</loc></url>" for i in range(900))
    client = _SitemapClient({"https://a.example/sitemap.xml": f"<urlset>{many}</urlset>"})
    urls = synth.sitemap_catalog_urls(client, "https://a.example")
    assert client.calls == ["https://a.example/sitemap.xml"]
    assert urls == ["https://a.example/venta"]


def test_synthesize_site_uses_sitemap_when_links_find_nothing():
    html = fixture("mandia_sale_p1.html")
    client = _SitemapClient({
        "https://agency.example/sitemap.xml": "<urlset><url><loc>https://agency.example/propiedades/venta</loc></url></urlset>",
        "https://agency.example/propiedades/venta": html,
    })
    spec, score, url = synth.synthesize_site(client, "https://agency.example", "<html><body>hola</body></html>")
    assert spec and url == "https://agency.example/propiedades/venta" and score.cards == 9


def test_sitemap_skipped_when_catalog_already_paginates():
    # Real catalog fixture plus an explicit page-2 link, so pagination is always detectable.
    html = fixture("mandia_sale_p1.html").replace("</body>", '<a href="/venta?page=2">2</a></body>')
    assert synth.detect_pagination(html, "https://agency.example/venta")["type"] == "query"
    client = _SitemapClient({"https://agency.example/venta": html})
    spec, _, url = synth.synthesize_site(client, "https://agency.example", '<a href="/venta">Comprar</a>')
    assert spec and url == "https://agency.example/venta"
    assert spec["enumeration"]["pagination"]["type"] == "query"
    assert not any("sitemap" in c for c in client.calls)


# --- a sale-only catalog beats the mixed one it filters (Issue #397) ---------------------------

def test_rentals_lower_a_catalog_score():
    base = "https://www.dlaurenzano.com"
    _, mixed = synth.synthesize(fixture("dlaurenzano_propiedades.html"), index_url="/propiedades", base_url=base)
    _, sale = synth.synthesize(fixture("dlaurenzano_propiedades_venta.html"),
                               index_url="/propiedades?operation[]=1", base_url=base)
    assert mixed.sale == 0.7 and sale.sale == 1.0
    assert sale.value > mixed.value


def test_synthesize_site_picks_the_sale_filter():
    base = "https://www.dlaurenzano.com"
    home = ('<html><body><a href="/propiedades">Propiedades</a>'
            '<a href="/propiedades?operation[]=1">Venta</a></body></html>')
    client = _SitemapClient({
        f"{base}/propiedades": fixture("dlaurenzano_propiedades.html"),
        f"{base}/propiedades?operation[]=1": fixture("dlaurenzano_propiedades_venta.html"),
    })
    spec, score, url = synth.synthesize_site(client, base, home)
    assert url == f"{base}/propiedades?operation[]=1"
    assert spec["enumeration"]["index_urls"] == ["/propiedades?operation[]=1"]
    assert all(pl.operation_type == "sale" for pl in score.listings)


# --- detail pages for what the cards lack (Issue #395) -----------------------------------------

CCACCIA = "https://www.ccacciapropiedades.com.ar"
CCACCIA_INDEX = "/propiedades.aspx?operacion=Venta"


def _ccaccia():
    return synth.synthesize(fixture("ccaccia_venta.html"), index_url=CCACCIA_INDEX, base_url=CCACCIA)


def test_ccaccia_cards_have_no_type_or_surface():
    spec, score = _ccaccia()
    assert spec and score.cards == 12 and score.kind == 0.0 and score.m2 == 0.0


def test_detail_fetch_reads_a_labelled_type_and_surfaces():
    _spec, score = _ccaccia()
    urls = [pl.canonical_url for pl in score.listings]
    client = _SitemapClient({urls[0]: fixture("ccaccia_ficha_261.html"),
                             urls[1]: fixture("ccaccia_ficha_275.html")})   # the third is a 404
    detail = synth.detail_fetch_for(client, score, CCACCIA)
    assert client.calls == urls[:3]                                         # a small sample, nothing more
    assert detail["only_if_missing"] == ["property_type"] and detail["max_per_run"] == 60
    assert detail["fields"]["property_type"]["transform"] == "property_type_label"
    assert set(detail["fields"]) == {"property_type", "covered_m2", "total_m2"}


def test_detail_fetch_reads_the_heading_when_there_is_no_label():
    _spec, score = _ccaccia()
    urls = [pl.canonical_url for pl in score.listings]
    client = _SitemapClient({urls[0]: fixture("desimonegrillo_detalle_cochera.html"),
                             urls[1]: fixture("desimonegrillo_detalle_depto.html")})
    detail = synth.detail_fetch_for(client, score, CCACCIA)
    assert detail["fields"]["property_type"] == {"source": "selector_text", "selector": "h1",
                                                 "transform": "infer_type"}


def test_detail_fetch_needs_two_thirds_of_the_sample():
    _spec, score = _ccaccia()
    urls = [pl.canonical_url for pl in score.listings]
    blank = "<html><body><h1>Propiedad</h1><p>Consultar</p></body></html>"
    client = _SitemapClient({urls[0]: fixture("ccaccia_ficha_261.html"), urls[1]: blank, urls[2]: blank})
    assert synth.detail_fetch_for(client, score, CCACCIA) is None


def test_detail_fetch_skips_cards_that_have_it_and_other_hosts():
    full = synth.Score(cards=5, kind=1.0, m2=1.0, listings=[object()])
    client = _SitemapClient({})
    assert synth.detail_fetch_for(client, full, CCACCIA) is None and client.calls == []
    _spec, score = _ccaccia()
    assert synth.detail_fetch_for(client, score, "https://another.example") is None
    assert client.calls == []                                               # never fetches off-site


def test_synthesized_ccaccia_spec_crawls_typed_listings_with_surfaces():
    routes = {CCACCIA: fixture("ccaccia_venta.html"), CCACCIA + "/": fixture("ccaccia_venta.html")}
    _spec, score = _ccaccia()
    for pl in score.listings:
        routes[pl.canonical_url] = fixture("ccaccia_ficha_261.html")
    client = _SitemapClient(routes)
    spec, _score, url = synth.synthesize_site(client, CCACCIA, fixture("ccaccia_venta.html"))
    assert url == CCACCIA and spec["detail_fetch"]["only_if_missing"] == ["property_type"]

    from types import SimpleNamespace

    from watcher.platforms.generic import GenericConfigAdapter

    site = SimpleNamespace(base_url=CCACCIA, platform="other")
    result = GenericConfigAdapter(site, client, spec=spec).crawl()
    assert result.complete and len(result.listings) == 12
    assert all(pl.property_type == "Departamento" for pl in result.listings)
    assert all(pl.covered_m2 == 58 and pl.total_m2 == 60 for pl in result.listings)


def test_infer_type_transform():
    from watcher.platforms.generic import _TRANSFORMS

    assert _TRANSFORMS["infer_type"]("Paternal Departamento ZP-M-57017834 Manuel Ricardo Trelles 1962") == (
        "Departamento")
    assert _TRANSFORMS["infer_type"]("Paternal Cochera DGA7970658 Camarones al 1400") == "Cochera"
    assert _TRANSFORMS["infer_type"]("Casa o PH en venta") == ""                  # ambiguous: no type


def test_synth_agreement_checks_identity_price_and_currency_together():
    def item(key, price, currency="USD", url=""):
        return SimpleNamespace(publication_id=key, canonical_url=url, native_price=price, native_currency=currency)

    base = "https://example.org/"
    a, b = item("a", 10), item("b", 20)
    truth = [a, b]
    assert agreement(truth, [b, a], base) == (1, 1, 1)
    assert agreement(truth, [item("x", 10), item("y", 20)], base) == (0, 0, 0)
    assert agreement(truth, [item("a", 20), item("b", 10)], base) == (1, 1, 0)
    assert agreement(truth, [a, item("b", 20, "ARS")], base) == (1, 1, 0.5)
    assert agreement(truth, [a, a], base) == (0, 0, 0)
    assert agreement(truth, [a], base) == (1, 0.5, 0.5)
    assert agreement(truth, [a, b, item("c", 30)], base) == (2 / 3, 1, 1)
    assert agreement([item("a", None)], [a], base) == (1, 1, 0)
    assert agreement([], [], base) == (0, 0, 0)
    assert agreement([item("1", 10, url="/p?id=1")],
                     [item("other", 10, url=base + "p?id=1#photos")], base) == (1, 1, 1)
    assert agreement([item("1", 10, url="/p?id=1")],
                     [item("other", 10, url="/p?id=2")], base) == (0, 0, 0)
    aliases = [item("a", 10, url="/first"), item("a", 10, url="/second")]
    assert agreement(aliases, aliases, base) == (0, 0, 0)
    linked = [item("a", 10, url="/a"), item("b", 20, url="/b")]
    conflicting = [item("a", 10, url="/b"), item("b", 20, url="/a")]
    assert agreement(linked, conflicting, base) == (0, 0, 0)


@pytest.mark.django_db
@pytest.mark.parametrize("changed_layout", [True, False])
def test_tokko_roster_can_install_a_replacement_sale_catalog(changed_layout):
    from watcher.platforms.generic import GenericConfigAdapter
    from watcher.platforms.registry import resolve_adapter
    from watcher.services import roster_triage

    base = "https://www.dlaurenzano.com"
    route = "/Venta" if changed_layout else "/propiedades/todas/venta"
    homepage = "Tokko Broker" + ("" if changed_layout else f'<a href="{route}">Ventas</a>')
    fetcher = _Fetcher({base: homepage, base + route: fixture("dlaurenzano_propiedades_venta.html")})
    outcome = roster_triage.triage_url(base, fetcher)
    assert outcome.bucket == "approved", outcome.reason
    assert outcome.listing_count == 10 and outcome.complete
    assert outcome.platform == Platform.OTHER and outcome.spec_origin == SiteConfig.Origin.INDUCED
    site = roster_triage._onboard(outcome, roster_triage._make_cmd())
    assert isinstance(resolve_adapter(site, None), GenericConfigAdapter)
    assert site.health.probation_runs_left > 0


def test_sale_fallback_excludes_rentals_off_origin_links_and_homepage():
    html = """<a href="/">Venta</a><a href="/alquiler">Ventas y alquileres</a>
              <a href="https://outside.invalid/ventas">Venta</a><a href="/comprar">Comprar</a>"""
    assert synth.catalog_links(html, "https://example.org", sales_only=True) == ["https://example.org/comprar"]


@pytest.mark.django_db
@pytest.mark.parametrize("status", [403, 429, 503])
def test_tokko_roster_stops_on_denial_or_outage(status):
    from watcher.services.roster_triage import triage_url

    base = "https://example.org"
    calls = []

    class Blocked(_Fetcher):
        def get(self, url, **kwargs):
            calls.append(url)
            if url == base + "/Venta":
                return FakeResponse("", status_code=status)
            return super().get(url, **kwargs)

    outcome = triage_url(base, Blocked({base: 'Tokko Broker <a href="/ventas">Ventas</a>'}))
    assert outcome.bucket != "approved"
    assert calls == [base + "/robots.txt", base, base + "/Venta"]


@pytest.mark.django_db
def test_tokko_roster_missing_types_cannot_auto_enable():
    from watcher.services.roster_triage import triage_url

    base = "https://www.ccacciapropiedades.com.ar"
    fetcher = _Fetcher({base: 'Tokko Broker <a href="/ventas">Ventas</a>',
                        base + "/ventas": fixture("ccaccia_venta.html")})
    outcome = triage_url(base, fetcher)
    assert outcome.bucket == "needs_review" and outcome.listing_count == 12
    assert "normalized item contract" in outcome.reason
