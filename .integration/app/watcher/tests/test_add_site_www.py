"""add_site: www-host fallback + both-host duplicate guard (Prompt #18 bug fix).

The public roster normalizes `www.` away, but many agencies' TLS certs / DNS
only cover the www host, so the apex raises SSLError/ConnectError even though
the site is fine. add_site must retry once on www rather than lose the candidate.
No network: the fetch layer is stubbed.
"""
import httpx
import pytest

from watcher.management.commands.add_site import Command, _host_variants
from watcher.models import Platform, Site


def test_host_variants_covers_both_forms():
    assert set(_host_variants("https://x.com")) == {
        "https://x.com", "https://x.com/", "https://www.x.com", "https://www.x.com/",
    }
    assert set(_host_variants("https://www.x.com")) == {
        "https://www.x.com", "https://www.x.com/", "https://x.com", "https://x.com/",
    }


class _Resp:
    status_code = 200
    text = "<html>ok</html>"


def _patch_siteclient(monkeypatch, failing_urls):
    """SiteClient stub: raises for `failing_urls`, else returns 200."""
    class FakeClient:
        def __init__(self, fetcher, site):
            self.site = site
        def get(self, url):
            if url in failing_urls:
                raise httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] hostname mismatch")
            return _Resp()
    monkeypatch.setattr("watcher.management.commands.add_site.SiteClient", FakeClient)


def test_apex_ssl_failure_falls_back_to_www(monkeypatch, db):
    _patch_siteclient(monkeypatch, failing_urls={"https://emonaco.com.ar"})
    site = Site(name="emonaco.com.ar", base_url="https://emonaco.com.ar", platform=Platform.OTHER)
    cmd = Command()
    resp, base_url, _client = cmd._get_homepage(fetcher=object(), site=site,
                                                base_url="https://emonaco.com.ar")
    assert resp.status_code == 200
    assert base_url == "https://www.emonaco.com.ar"   # adopted the working host
    assert site.base_url == "https://www.emonaco.com.ar"


def test_www_failure_is_not_retried_again(monkeypatch, db):
    # Already a www host -> nothing left to fall back to; the error propagates.
    _patch_siteclient(monkeypatch, failing_urls={"https://www.dead.com.ar"})
    site = Site(name="dead", base_url="https://www.dead.com.ar", platform=Platform.OTHER)
    with pytest.raises(httpx.ConnectError):
        Command()._get_homepage(fetcher=object(), site=site, base_url="https://www.dead.com.ar")


def test_reachable_apex_is_used_unchanged(monkeypatch, db):
    _patch_siteclient(monkeypatch, failing_urls=set())
    site = Site(name="ok", base_url="https://ok.com.ar", platform=Platform.OTHER)
    resp, base_url, _ = Command()._get_homepage(fetcher=object(), site=site,
                                                base_url="https://ok.com.ar")
    assert resp.status_code == 200 and base_url == "https://ok.com.ar"
