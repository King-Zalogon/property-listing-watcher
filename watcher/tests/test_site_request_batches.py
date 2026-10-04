"""Bounded pending-request batches stay sequential and share a single Fetcher."""
import time
from threading import Lock
from types import SimpleNamespace

import pytest

from watcher.cloud.site_requests import MAX_PER_CYCLE, MAX_REQUEST_LIMIT, process_site_requests


class _Client:
    def __init__(self, pending):
        self.pending = pending
        self.request_limit = None
        self.updates = []

    def update(self, table, filters, values):
        self.updates.append((table, filters, values))

    def select(self, table, params):
        if params.get("status") == "eq.pending":
            self.request_limit = int(params["limit"])
            return self.pending[:self.request_limit]
        return []


@pytest.mark.parametrize(("limit", "expected"), [(None, MAX_PER_CYCLE), (2, 2), (MAX_REQUEST_LIMIT, MAX_REQUEST_LIMIT)])
def test_pending_site_requests_are_bounded_sequential_and_share_fetcher(monkeypatch, limit, expected):
    from watcher.cloud import site_requests

    queued = [{"id": i, "url": f"https://agency-{i}.example/"} for i in range(1, MAX_REQUEST_LIMIT + 2)]
    client = _Client(queued)
    fetcher = object()
    in_flight = Lock()
    events = []

    monkeypatch.setattr(site_requests, "_known_site", lambda _url: None)
    monkeypatch.setattr(site_requests, "_persist_candidate", lambda _outcome: None)

    def triage(url, shared_fetcher, _cmd):
        assert in_flight.acquire(blocking=False), "requests must not be crawled concurrently"
        try:
            assert shared_fetcher is fetcher, "a batch must reuse one Fetcher"
            events.append(("start", url))
            time.sleep(0.002)  # let an accidental worker pool overlap this live-request stand-in
            return SimpleNamespace(bucket="rejected", reason="fixture rejection")
        finally:
            events.append(("end", url))
            in_flight.release()

    options = {"fetcher": fetcher, "triage": triage, "is_private": lambda _url: False}
    if limit is not None:
        options["limit"] = limit
    report = process_site_requests(client, **options)

    assert client.request_limit == expected
    assert len(report.processed) == expected
    assert all(status == "rejected" for _, status, _ in report.processed)
    assert [kind for kind, _ in events] == [kind for _ in range(expected) for kind in ("start", "end")]
    assert len(client.updates) == 1 + expected * 2  # stale reset + processing and result for each request


@pytest.mark.parametrize("limit", [0, -1, MAX_REQUEST_LIMIT + 1, True])
def test_service_rejects_invalid_limit_before_cloud_requests(limit):
    class _UnusedClient:
        def update(self, *args):
            pytest.fail("invalid limits must be rejected before cloud calls")

        def select(self, *args):
            pytest.fail("invalid limits must be rejected before cloud calls")

    with pytest.raises(ValueError, match="site request limit must be between 1 and 20"):
        process_site_requests(_UnusedClient(), limit=limit)
