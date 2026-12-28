import logging
import time

import httpx
import pytest

from watcher.fetch.fetcher import CrawlBudgetExceeded, Fetcher


class _Site:
    name = "Example Agency"


def test_site_budget_is_checked_between_requests_after_inflight_request_finishes():
    calls = []

    def respond(request):
        calls.append(request.url.path)
        time.sleep(0.02)
        return httpx.Response(200, text="ok")

    fetcher = Fetcher(
        "test", delay_seconds=0, max_retries=1,
        transport=httpx.MockTransport(respond),
    )
    with fetcher.crawl_context(_Site(), 0.01) as telemetry:
        assert fetcher.get("https://example.test/page-1").status_code == 200
        with pytest.raises(CrawlBudgetExceeded):
            fetcher.get("https://example.test/page-2")
    assert calls == ["/page-1"]
    assert telemetry.pages_fetched == telemetry.requests_attempted == 1
    fetcher.close()


@pytest.mark.parametrize("first_response", [
    httpx.Response(503, text="busy"),
    httpx.ReadTimeout("read timeout"),
])
def test_retries_are_counted_and_progress_logs_never_include_query_values(
    first_response, caplog,
):
    responses = [first_response, httpx.Response(200, text="ok")]

    def respond(_request):
        response = responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    fetcher = Fetcher(
        "test", delay_seconds=0, max_retries=2,
        transport=httpx.MockTransport(respond),
    )
    caplog.set_level(logging.INFO, logger="watcher.fetch.fetcher")
    with fetcher.crawl_context(_Site(), 1) as telemetry:
        response = fetcher.get("https://example.test/search?api_key=do-not-log&token=secret")
    assert response.status_code == 200
    assert telemetry.requests_attempted == 2
    assert telemetry.pages_fetched == 1
    assert telemetry.retry_count == 1
    assert telemetry.http_error_count == 1
    assert telemetry.last_progress == "request 1 completed"
    assert "do-not-log" not in caplog.text and "secret" not in caplog.text
    assert '"event": "site_crawl_progress"' in caplog.text
    fetcher.close()


def test_nested_optional_limits_include_redirects_retries_and_waits(monkeypatch):
    calls = []

    def respond(request):
        calls.append(request.url.path)
        if request.url.path == "/start":
            return httpx.Response(302, headers={"Location": "/next"})
        return httpx.Response(503)

    with Fetcher("test", delay_seconds=0, guard=lambda url: None,
                 transport=httpx.MockTransport(respond)) as fetcher:
        with fetcher.optional_budget(180, 2), fetcher.optional_budget(300, 60):
            with pytest.raises(CrawlBudgetExceeded):
                fetcher.get("https://example.test/start")
        assert calls == ["/start", "/next"]
        monkeypatch.setattr(time, "sleep", lambda seconds: pytest.fail("must defer rather than sleep past deadline"))
        with fetcher.optional_budget(1, 10), pytest.raises(CrawlBudgetExceeded):
            fetcher._wait(5)


def test_repair_skips_when_catalog_spent_site_budget():
    from watcher.services.config_repair import propose_repair

    with Fetcher("test", delay_seconds=0) as fetcher:
        site = _Site()
        site.pk = 1
        with fetcher.crawl_context(site, 0):
            pass
        proposal, reason = propose_repair(site, fetcher)
        assert proposal is None and "no remaining site budget" in reason


def test_planned_wait_keeps_deadlines_and_backoff(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    monkeypatch.setattr(time, "sleep", lambda seconds: now.__setitem__(0, now[0] + seconds))
    host = "example.test"
    with Fetcher("test", delay_seconds=5) as fetcher, fetcher.crawl_context(_Site(), 140) as costs:
        fetcher.pacer.set_crawl_delay(host, 60)
        fetcher._last_request = now[0]
        fetcher.pacer.record(host, 200)
        fetcher._throttle("https://example.test/page")
        assert costs.elapsed_seconds == 60 and costs.planned_wait_seconds == 55
        fetcher._last_request = now[0]
        fetcher.pacer.record(host, 429, retry_after=90)
        with fetcher.optional_budget(300, 5):
            with pytest.raises(CrawlBudgetExceeded):
                fetcher._throttle("https://example.test/detail")
        assert costs.planned_wait_seconds == 55
        fetcher._throttle("https://example.test/page")
        assert costs.elapsed_seconds == 150 and costs.planned_wait_seconds == 110
        with pytest.raises(CrawlBudgetExceeded):
            costs.check_deadline()


@pytest.mark.parametrize(("path", "status", "absent"), [
    ("robots.txt", 404, 1), ("robots.txt", 410, 1), ("robots.txt", 403, 0),
    ("robots.txt", 503, 0), ("Venta", 404, 0),
])
def test_only_absent_robots_are_counted_separately(path, status, absent):
    transport = httpx.MockTransport(lambda req: httpx.Response(status))
    with Fetcher("test", delay_seconds=0, max_retries=1, transport=transport) as fetcher:
        with fetcher.crawl_context(_Site(), 10) as costs:
            fetcher.get(f"https://example.test/{path}", check_robots=False)
            assert costs.http_error_count == 1 and costs.absent_robots == absent


def test_optional_detail_floor_is_measured_once(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    monkeypatch.setattr(time, "sleep", lambda seconds: now.__setitem__(0, now[0] + seconds))
    with Fetcher("test", delay_seconds=5) as fetcher, fetcher.crawl_context(_Site(), 60) as costs:
        fetcher._last_request = now[0]
        fetcher._throttle("https://example.test/catalog")
        assert costs.elapsed_seconds == 5 and costs.planned_wait_seconds == 0
        fetcher._last_request = now[0]
        with fetcher.optional_budget(30, 2):
            fetcher._throttle("https://example.test/detail")
        assert costs.elapsed_seconds == 10 and costs.planned_wait_seconds == 5
