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
