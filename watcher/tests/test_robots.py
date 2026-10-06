"""robots.txt allow/deny decisions (no network)."""
from types import SimpleNamespace

import httpx
import pytest

from watcher.fetch.fetcher import Fetcher, RobotsDisallowed, SiteClient
from watcher.fetch.robots import RobotsPolicy, load_robots

UA = "PropertyWatcher/0.1"


def test_empty_robots_allows_everything():
    policy = RobotsPolicy("", UA)
    assert policy.allowed("https://x/anything")
    assert policy.allowed("https://x/p/123-foo")


def test_disallow_is_respected():
    body = "User-agent: *\nDisallow: /private\n"
    policy = RobotsPolicy(body, UA)
    assert policy.allowed("https://x/public/page")
    assert not policy.allowed("https://x/private/secret")


def test_disallow_all():
    policy = RobotsPolicy("User-agent: *\nDisallow: /\n", UA)
    assert not policy.allowed("https://x/")
    assert not policy.allowed("https://x/Venta")


# Redirects from a SiteClient stay within the configured site and obey its robots policy.
def _site_client(handler):
    fetcher = Fetcher(
        UA, delay_seconds=0, max_retries=1, guard=lambda url: None,
        transport=httpx.MockTransport(handler),
    )
    site = SimpleNamespace(
        base_url="https://agency.test", pk=None, robots_body="", robots_checked_at=None
    )
    return fetcher, SiteClient(fetcher, site)


def test_site_client_blocks_redirect_to_robots_disallowed_path():
    requested = []

    def handler(request):
        requested.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private\n")
        if request.url.path == "/go":
            return httpx.Response(302, headers={"location": "/private/listings"})
        return httpx.Response(200, text="should not be fetched")

    fetcher, client = _site_client(handler)
    try:
        with pytest.raises(RobotsDisallowed):
            client.get("https://agency.test/go")
        assert requested == ["https://agency.test/robots.txt", "https://agency.test/go"]
    finally:
        fetcher.close()


def test_site_client_follows_allowed_redirect_within_site():
    requested = []

    def handler(request):
        requested.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private\n")
        if request.url.path == "/go":
            return httpx.Response(302, headers={"location": "/public/listings"})
        return httpx.Response(200, text="ok")

    fetcher, client = _site_client(handler)
    try:
        assert client.get("https://agency.test/go").text == "ok"
        assert requested[-1] == "https://agency.test/public/listings"
    finally:
        fetcher.close()


def test_site_client_allows_apex_to_www_redirect():
    requested = []

    def handler(request):
        requested.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        if request.url.host == "agency.test":
            return httpx.Response(301, headers={"location": "https://www.agency.test/listings"})
        return httpx.Response(200, text="ok")

    fetcher, client = _site_client(handler)
    try:
        assert client.get("https://agency.test/go").text == "ok"
        assert requested[-1] == "https://www.agency.test/listings"
    finally:
        fetcher.close()


def test_site_client_blocks_cross_site_redirect():
    requested = []

    def handler(request):
        requested.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(302, headers={"location": "https://outside.test/listings"})

    fetcher, client = _site_client(handler)
    try:
        with pytest.raises(RobotsDisallowed):
            client.get("https://agency.test/go")
        assert requested == ["https://agency.test/robots.txt", "https://agency.test/go"]
    finally:
        fetcher.close()


def test_site_client_allows_explicit_direct_external_get_without_redirect():
    requested = []

    def handler(request):
        requested.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text="api result")

    fetcher, client = _site_client(handler)
    try:
        assert client.get("https://api.vendor.test/search").text == "api result"
        assert requested[-1] == "https://api.vendor.test/search"
    finally:
        fetcher.close()


class _FakeFetcher:
    user_agent = UA

    def __init__(self, *, response=None, error=None):
        self.response = response
        self.error = error
        self.requests = []

    def get(self, url, check_robots=True):
        self.requests.append((url, check_robots))
        if self.error:
            raise self.error
        return self.response


def _unsaved_site():
    site = SimpleNamespace(base_url="https://agency.test", pk=None)

    def unexpected_save(**kwargs):
        pytest.fail("robots lookup must not persist an unsaved dry-run Site")

    site.save = unexpected_save
    return site


def test_load_robots_parses_successful_response():
    fetcher = _FakeFetcher(response=SimpleNamespace(
        status_code=200,
        text="User-agent: *\nDisallow: /private\n",
    ))
    policy = load_robots(fetcher, _unsaved_site())

    assert policy.allowed("https://agency.test/public")
    assert not policy.allowed("https://agency.test/private")
    assert fetcher.requests == [("https://agency.test/robots.txt", False)]


def test_load_robots_keeps_404_unavailable_behavior():
    fetcher = _FakeFetcher(response=SimpleNamespace(status_code=404, text=""))
    policy = load_robots(fetcher, _unsaved_site())

    assert policy.allowed("https://agency.test/listings")


@pytest.mark.parametrize("status_code", [500, 503])
def test_load_robots_denies_all_on_server_error(status_code):
    fetcher = _FakeFetcher(response=SimpleNamespace(status_code=status_code, text=""))
    policy = load_robots(fetcher, _unsaved_site())

    assert not policy.allowed("https://agency.test/")
    assert not policy.allowed("https://agency.test/listings")


def test_load_robots_denies_all_on_fetch_exception():
    fetcher = _FakeFetcher(error=TimeoutError("robots unavailable"))
    policy = load_robots(fetcher, _unsaved_site())

    assert not policy.allowed("https://agency.test/")
    assert not policy.allowed("https://agency.test/listings")
