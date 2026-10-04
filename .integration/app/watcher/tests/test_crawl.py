"""Enumeration walk: sentinel completion, breakage, and transient-failure cases."""
from types import SimpleNamespace

from watcher.platforms.tokko import TokkoAdapter

from .conftest import BASE_URL, FakeClient, FakeResponse, fixture


def _routes(**kw):
    return {f"{BASE_URL}/Venta": kw["page1"], **{
        f"{BASE_URL}/Venta?p={p}": body for p, body in kw["pages"].items()
    }}


def test_crawl_walks_until_sentinel(fake_site):
    client = FakeClient(_routes(
        page1=fixture("venta_page1.html"),
        pages={2: fixture("venta_p2.html"), 3: fixture("venta_end.html")},
    ))
    result = TokkoAdapter(fake_site, client).crawl()
    assert result.complete is True
    assert result.anomaly is False
    assert len(result.listings) == 40  # 20 + 20 distinct, deduped
    assert result.pages_fetched == 3


def test_crawl_breakage_on_broken_page1(fake_site):
    client = FakeClient({f"{BASE_URL}/Venta": fixture("venta_broken.html")})
    result = TokkoAdapter(fake_site, client).crawl()
    assert result.anomaly is True
    assert result.listings == []
    assert result.complete is False


def test_crawl_incomplete_on_http_error_is_not_anomaly(fake_site):
    client = FakeClient(_routes(
        page1=fixture("venta_page1.html"),
        pages={2: FakeResponse("", status_code=500)},
    ))
    result = TokkoAdapter(fake_site, client).crawl()
    assert result.complete is False
    assert result.anomaly is False  # transient network failure, not a break
    assert len(result.listings) == 20


# --- Prompt #25: per-site configurable Tokko catalog path -------------------

def test_default_category_path_and_pagination_unchanged(fake_site):
    a = TokkoAdapter(fake_site, client=None)
    assert a.category_path == "/Venta"
    assert a._page_url(BASE_URL, 2) == f"{BASE_URL}/Venta?p=2"   # classic ?p=N


def test_site_config_overrides_category_path_with_query_aware_pagination():
    # A query-filtered catalog path paginates with '&p=' (not a second '?').
    site = SimpleNamespace(
        base_url=BASE_URL,
        site_config={"tokko_category_path": "/propiedades?operationType[]=venta"},
    )
    a = TokkoAdapter(site, client=None)
    assert a.category_path == "/propiedades?operationType[]=venta"
    assert a._page_url(BASE_URL, 2) == f"{BASE_URL}/propiedades?operationType[]=venta&p=2"


def test_site_config_slug_override_uses_plain_pagination():
    site = SimpleNamespace(base_url=BASE_URL, site_config={"tokko_category_path": "/comprar"})
    a = TokkoAdapter(site, client=None)
    assert a._page_url(BASE_URL, 3) == f"{BASE_URL}/comprar?p=3"


def test_crawl_uses_overridden_path(fake_site):
    # With the override, enumeration hits /comprar, not /Venta.
    site = SimpleNamespace(base_url=BASE_URL, site_config={"tokko_category_path": "/comprar"})
    client = FakeClient({
        f"{BASE_URL}/comprar": fixture("venta_page1.html"),
        f"{BASE_URL}/comprar?p=2": fixture("venta_end.html"),
    })
    result = TokkoAdapter(site, client).crawl()
    assert result.complete is True and len(result.listings) == 20
