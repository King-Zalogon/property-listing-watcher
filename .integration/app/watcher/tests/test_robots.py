"""robots.txt allow/deny decisions (no network)."""
from watcher.fetch.robots import RobotsPolicy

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
