"""Issue #161: the crawler never fetches the local network, whatever a submitted URL or a redirect says."""
import httpx
import pytest

from watcher.fetch.fetcher import Fetcher
from watcher.fetch.netguard import BlockedTarget, blocked_reason, check_url

PUBLIC = "93.184.216.34"


def resolver(*addresses):
    """A stand-in for socket.getaddrinfo that answers with the given addresses."""
    return lambda host, port: [(None, None, None, "", (a, 0)) for a in addresses]


def public(host, port):
    return resolver(PUBLIC)(host, port)


@pytest.mark.parametrize("url", [
    "https://agency.com.ar/", "http://www.agency.com.ar/propiedades?p=2", "https://agency.com.ar:443/",
    "http://agency.com.ar:80/x", "https://93.184.216.34/", "https://sub.domain.agency.com.ar/venta",
])
def test_ordinary_public_urls_pass(url):
    assert blocked_reason(url, public) is None


@pytest.mark.parametrize("url, why", [
    ("http://localhost/", "local"),
    ("http://LOCALHOST./", "local"),
    ("http://printer.local/", "local"),
    ("http://nas.internal/", "local"),
    ("http://router.lan/", "local"),
    ("http://intranet/", "dot"),
    ("http://127.0.0.1/", "private"),
    ("http://127.1.2.3/", "private"),
    ("http://10.0.0.5/", "private"),
    ("http://172.16.4.4/", "private"),
    ("http://192.168.1.1/", "private"),
    ("http://169.254.169.254/latest/meta-data/", "private"),   # cloud metadata
    ("http://100.64.0.1/", "private"),                          # carrier-grade NAT
    ("http://0.0.0.0/", "private"),
    ("http://224.0.0.1/", "private"),                           # multicast
    ("http://[::1]/", "private"),
    ("http://[fe80::1]/", "private"),
    ("http://[fc00::1]/", "private"),
    ("http://[::ffff:10.0.0.1]/", "private"),                   # IPv4-mapped IPv6
    ("http://[::ffff:127.0.0.1]/", "private"),
    ("ftp://agency.com.ar/", "http"),
    ("file:///etc/passwd", "http"),
    ("gopher://agency.com.ar/", "http"),
    ("https://user:pass@agency.com.ar/", "credentials"),
    ("https://user@agency.com.ar/", "credentials"),
    ("http://agency.com.ar:8080/", "port"),
    ("https://agency.com.ar:22/", "port"),
    ("http://agency.com.ar:0/", "port"),
    ("not a url", "http"),
    ("https:///path", "host"),
])
def test_dangerous_or_odd_urls_are_refused(url, why):
    assert blocked_reason(url, public) is not None


def test_a_name_that_resolves_to_a_private_address_is_refused():
    assert "private" in blocked_reason("https://innocent.example.com/", resolver("10.1.2.3"))
    assert blocked_reason("https://innocent.example.com/", resolver("169.254.169.254")) is not None


def test_one_private_answer_among_public_ones_is_enough_to_refuse():
    assert blocked_reason("https://mixed.example.com/", resolver(PUBLIC, "192.168.0.10")) is not None


def test_ipv6_answers_are_checked_too():
    assert blocked_reason("https://v6.example.com/", resolver("::1")) is not None
    assert blocked_reason("https://v6.example.com/", resolver("::ffff:10.0.0.1")) is not None
    assert blocked_reason("https://v6.example.com/", resolver("2606:4700:4700::1111")) is None


def test_a_decimal_or_hex_ip_literal_is_refused_through_resolution():
    # "http://2130706433/" is 127.0.0.1 written as one number; resolvers expand it, the guard sees the result.
    assert blocked_reason("http://2130706433/", resolver("127.0.0.1")) is not None
    assert blocked_reason("http://0x7f000001/", resolver("127.0.0.1")) is not None


def test_an_unresolvable_name_is_not_refused_it_just_fails_to_fetch():
    def nxdomain(host, port):
        raise OSError("name not known")

    assert blocked_reason("https://nope.example.com/", nxdomain) is None


def test_check_url_raises_with_the_reason():
    with pytest.raises(BlockedTarget, match="private or local"):
        check_url("http://10.0.0.1/", public)


# -- the Fetcher applies it to every hop --------------------------------------------------------

def _fetcher(handler, resolve=public):
    guard = lambda url: check_url(url, resolve)  # noqa: E731
    return Fetcher("UA", delay_seconds=0, max_retries=1, guard=guard, transport=httpx.MockTransport(handler))


def test_a_redirect_to_a_private_address_is_not_followed():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        if request.url.host == "agency.com.ar":
            return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data/"})
        return httpx.Response(200, text="secret")

    with pytest.raises(BlockedTarget):
        _fetcher(handler).get("https://agency.com.ar/")
    assert seen == ["https://agency.com.ar/"]                 # the metadata URL was never requested


def test_a_redirect_to_a_name_that_resolves_private_is_not_followed():
    def resolve(host, port):
        return resolver("10.0.0.9" if host == "evil.example.com" else PUBLIC)(host, port)

    def handler(request):
        if request.url.host == "agency.com.ar":
            return httpx.Response(301, headers={"location": "https://evil.example.com/x"})
        return httpx.Response(200, text="secret")

    with pytest.raises(BlockedTarget):
        _fetcher(handler, resolve).get("https://agency.com.ar/")


def test_ordinary_redirects_are_followed_and_relative_locations_resolved():
    def handler(request):
        if request.url.path == "/":
            return httpx.Response(301, headers={"location": "/venta"})
        if request.url.path == "/venta":
            return httpx.Response(302, headers={"location": "https://www.agency.com.ar/venta/1"})
        return httpx.Response(200, text="ok " + str(request.url))

    resp = _fetcher(handler).get("https://agency.com.ar/")
    assert resp.status_code == 200 and resp.text == "ok https://www.agency.com.ar/venta/1"


def test_a_redirect_loop_stops():
    def handler(request):
        return httpx.Response(302, headers={"location": "/again"})

    with pytest.raises(httpx.TooManyRedirects):
        _fetcher(handler).get("https://agency.com.ar/")


def test_the_first_url_is_checked_before_anything_is_sent():
    def handler(request):
        raise AssertionError("must not be requested")

    with pytest.raises(BlockedTarget):
        _fetcher(handler).get("http://127.0.0.1:8000/admin/")


def test_a_json_post_is_guarded_too():
    def handler(request):
        raise AssertionError("must not be requested")

    with pytest.raises(BlockedTarget):
        _fetcher(handler).post_json("http://192.168.0.1/api", {"a": 1})


def test_without_a_guard_redirects_are_followed_by_httpx_as_before():
    def handler(request):
        if request.url.path == "/":
            return httpx.Response(302, headers={"location": "/venta"})
        return httpx.Response(200, text="plain")

    fetcher = Fetcher("UA", delay_seconds=0, max_retries=1, transport=httpx.MockTransport(handler))
    assert fetcher.get("https://agency.com.ar/").text == "plain"


def test_build_fetcher_turns_the_guard_on(settings):
    from watcher.fetch.fetcher import build_fetcher
    assert build_fetcher().guard is check_url
