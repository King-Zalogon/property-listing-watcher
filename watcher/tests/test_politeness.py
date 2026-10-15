"""Per-host pacing (Issue #251): Crawl-delay, adaptive backoff, Retry-After; never below the global floor."""
import httpx

from watcher.fetch import fetcher as fetcher_module
from watcher.fetch.fetcher import Fetcher, SiteClient
from watcher.fetch.politeness import MAX_GAP_SECONDS, MAX_RETRY_AFTER_SECONDS, HostPacer, parse_retry_after
from watcher.fetch.robots import RobotsPolicy


def test_the_gap_never_goes_below_the_floor():
    pacer = HostPacer(5)
    pacer.set_crawl_delay("a.test", 1)          # a site asking for less than our floor changes nothing
    assert pacer.gap("a.test") == 5
    for _ in range(5):
        pacer.record("a.test", 200, 0.1)
    assert pacer.gap("a.test") == 5


def test_crawl_delay_is_honoured_and_capped():
    pacer = HostPacer(5)
    pacer.set_crawl_delay("a.test", 20)
    pacer.set_crawl_delay("b.test", 9999)
    assert pacer.gap("a.test") == 20
    assert pacer.gap("b.test") == MAX_GAP_SECONDS
    assert pacer.gap("c.test") == 5             # other hosts are unaffected


def test_a_struggling_host_is_backed_off_then_recovers():
    pacer = HostPacer(5)
    for expected in (10, 20, 40, 60, 60):       # doubles, capped
        pacer.record("a.test", 503, 0.2)
        assert pacer.gap("a.test") == expected
    for expected in (30, 15, 7.5, 5):           # every healthy answer halves it back to the floor
        pacer.record("a.test", 200, 0.2)
        assert pacer.gap("a.test") == expected
    pacer.record("a.test", 429, 0.2)
    assert pacer.gap("a.test") == 10
    pacer.record("a.test", 200, 30.0)           # a very slow answer counts as struggling too
    assert pacer.gap("a.test") == 20


def test_wait_seconds_counts_from_the_last_answer():
    pacer = HostPacer(5)
    assert pacer.wait_seconds("a.test", now=100) == 0
    pacer.record("a.test", 200, 0.1, now=100)
    assert pacer.wait_seconds("a.test", now=102) == 3
    assert pacer.wait_seconds("a.test", now=110) == 0


def test_retry_after_is_parsed_and_capped():
    assert parse_retry_after("30") == 30
    assert parse_retry_after("100000") == MAX_RETRY_AFTER_SECONDS
    assert parse_retry_after("Wed, 21 Oct 2026 07:28:00 GMT", now=1792567650) == 30   # HTTP date, 30 s ahead
    assert parse_retry_after("soon") is None and parse_retry_after(None) is None
    pacer = HostPacer(5)
    pacer.record("a.test", 429, 0.1, retry_after=45)
    assert pacer.gap("a.test") == 45


def test_robots_crawl_delay_is_read_for_our_agent():
    policy = RobotsPolicy("User-agent: *\nCrawl-delay: 12\nDisallow: /admin\n", "PropertyWatcher/0.1")
    assert policy.crawl_delay == 12
    assert RobotsPolicy("", "PropertyWatcher/0.1").crawl_delay is None
    assert RobotsPolicy.deny_all("PropertyWatcher/0.1").crawl_delay is None
    assert RobotsPolicy("User-agent: *\nDisallow: /x\n", "PropertyWatcher/0.1").crawl_delay is None


class _Site:
    name = "Example"
    base_url = "https://example.test"
    pk = None
    robots_body = ""
    robots_checked_at = None


def test_site_client_applies_the_sites_crawl_delay(monkeypatch):
    def respond(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nCrawl-delay: 20\n")
        return httpx.Response(200, text="ok")

    monkeypatch.setattr(fetcher_module.time, "sleep", lambda s: None)
    fetcher = Fetcher("PropertyWatcher/0.1", delay_seconds=5, transport=httpx.MockTransport(respond))
    SiteClient(fetcher, _Site())
    assert fetcher.pacer.gap("example.test") == 20
    assert fetcher.pacer.gap("other.test") == 5
    fetcher.close()


def test_retry_after_makes_the_retry_wait_at_least_that_long(monkeypatch):
    sleeps = []
    monkeypatch.setattr(fetcher_module.time, "sleep", lambda s: sleeps.append(s))
    answers = iter([httpx.Response(429, headers={"retry-after": "30"}, text="slow down"), httpx.Response(200, text="ok")])
    fetcher = Fetcher("t", delay_seconds=1, max_retries=3, transport=httpx.MockTransport(lambda r: next(answers)))
    assert fetcher.get("https://example.test/page").status_code == 200
    assert max(sleeps) >= 30
    fetcher.close()


def test_a_healthy_host_costs_nothing_extra(monkeypatch):
    sleeps = []
    monkeypatch.setattr(fetcher_module.time, "sleep", lambda s: sleeps.append(s))
    fetcher = Fetcher("t", delay_seconds=0, transport=httpx.MockTransport(lambda r: httpx.Response(200, text="ok")))
    for i in range(3):
        fetcher.get(f"https://example.test/{i}")
    assert sleeps == []
    fetcher.close()
