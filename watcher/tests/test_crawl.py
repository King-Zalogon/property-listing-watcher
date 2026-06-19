"""Enumeration walk: sentinel completion, breakage, and transient-failure cases."""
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
