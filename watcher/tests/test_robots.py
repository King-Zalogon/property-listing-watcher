"""robots.txt allow/deny decisions (no network)."""
from types import SimpleNamespace

import pytest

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
