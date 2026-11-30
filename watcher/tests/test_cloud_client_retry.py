"""Issue #365: a TLS record corrupted in transit (SSLV3_ALERT_BAD_RECORD_MAC) dropped the owner's push. Idempotent
requests retry on a transport error; inserts, conditional updates and RPCs do not; HTTP errors are answers."""
import httpx
import pytest

from watcher.cloud import client as client_mod
from watcher.cloud.client import CloudClient, CloudError

BAD_MAC = "[SSL: SSLV3_ALERT_BAD_RECORD_MAC] ssl/tls alert bad record mac (_ssl.c:2590)"


def _client(failures, status=200, body=b"[]"):
    calls = []

    def handler(request):
        calls.append(request.method)
        if len(calls) <= failures:
            raise httpx.ReadError(BAD_MAC, request=request)
        return httpx.Response(status, content=body)

    return CloudClient("https://x.supabase.co", "sb_secret_test", transport=httpx.MockTransport(handler)), calls


def test_an_upsert_survives_dropped_connections():
    c, calls = _client(failures=2)
    assert c.upsert("price_points", [{"listing_id": 1, "at": "2026-11-30"}], on_conflict="listing_id,at") == 1
    assert calls == ["POST", "POST", "POST"]


def test_reads_deletes_and_plain_updates_retry_too():
    for call, method in ((lambda c: c.select("listings"), "GET"), (lambda c: c.delete("listings", {"id": "eq.1"}), "DELETE"),
                         (lambda c: c.update("listings", {"id": "eq.1"}, {"status": "active"}), "PATCH")):
        c, calls = _client(failures=1)
        call(c)
        assert calls == [method, method]


def test_after_the_last_retry_the_error_surfaces():
    c, calls = _client(failures=10)
    with pytest.raises(httpx.ReadError, match="BAD_RECORD_MAC"):
        c.upsert("price_points", [{"listing_id": 1}])
    assert len(calls) == 1 + len(client_mod.RETRY_DELAYS)


@pytest.mark.parametrize("call", [
    lambda c: c.insert("events", [{"x": 1}]),                                            # could insert twice
    lambda c: c.update("run_requests", {"status": "eq.pending"}, {"status": "running"}, returning=True),
    lambda c: c.rpc("claim_something"),
])
def test_non_idempotent_requests_are_sent_once(call):
    c, calls = _client(failures=1)
    with pytest.raises(httpx.ReadError):
        call(c)
    assert len(calls) == 1


def test_an_http_error_is_an_answer_not_retried():
    c, calls = _client(failures=0, status=400, body=b'{"message": "column x does not exist"}')
    with pytest.raises(CloudError, match="HTTP 400"):
        c.upsert("listings", [{"id": 1}])
    assert calls == ["POST"]
