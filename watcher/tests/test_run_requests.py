"""Issue #125: the laptop side of the web "Run now" button, against an in-memory cloud.

The real RLS, the one-open-request index and PostgREST behavior are covered in test_cloud.py (CI)."""
from datetime import UTC, datetime, timedelta
from io import StringIO
from types import SimpleNamespace

import httpx
import pytest
from django.core.management import CommandError, call_command
from django.utils import timezone

from watcher.cloud import run_requests
from watcher.models import WatchRun
from watcher.services import crawl_lock


class FakeCloud:
    """select / update / upsert for run_requests and sync_meta, with the eq. / lt. filters used."""

    def __init__(self):
        self.rows = []          # run_requests
        self.meta = {}
        self._next = 1

    def add(self, status="pending", started_at=None, **extra):
        row = {"id": self._next, "status": status, "result": "", "requested_at": f"2026-10-04T10:0{self._next}:00+00:00",
               "started_at": started_at, "finished_at": None, **extra}
        self._next += 1
        self.rows.append(row)
        return row

    @staticmethod
    def _match(row, filters):
        for key, spec in filters.items():
            if key in ("order", "limit", "select"):
                continue
            op, _, val = spec.partition(".")
            cur = row.get(key)
            if op == "eq" and str(cur) != val:
                return False
            if op == "lt" and not (cur is not None and str(cur) < val):
                return False
        return True

    def select(self, table, params=None):
        params = params or {}
        rows = [r for r in self.rows if self._match(r, params)]
        rows.sort(key=lambda r: r["requested_at"])
        return [dict(r) for r in rows[: int(params["limit"])]] if "limit" in params else [dict(r) for r in rows]

    def update(self, table, filters, values, returning=False):
        hit = [r for r in self.rows if self._match(r, filters)]
        for r in hit:
            r.update(values)
        return [dict(r) for r in hit] if returning else None

    def upsert(self, table, rows, on_conflict="id"):
        for row in rows:
            self.meta[row["key"]] = row["value"]
        return len(list(rows))


@pytest.fixture
def cloud():
    return FakeCloud()


def _row(cloud, rid):
    return next(r for r in cloud.rows if r["id"] == rid)


def test_every_poll_stamps_the_laptop_heartbeat(cloud):
    msg = run_requests.process(cloud, runner=lambda: pytest.fail("nothing to run"))
    assert "no pending run request" in msg
    assert "last_poll_at" in cloud.meta


def test_a_pending_request_is_claimed_run_and_reported(cloud):
    cloud.add()
    seen = {}

    def runner():
        seen["status_during_run"] = _row(cloud, 1)["status"]
        return "Hakim: 40 listings checked, 2 new, 1 price changes"

    assert run_requests.process(cloud, runner=runner) == "request 1 done"
    assert seen["status_during_run"] == "running"
    row = _row(cloud, 1)
    assert row["status"] == "done" and row["finished_at"] and row["started_at"]
    assert row["result"] == "Hakim: 40 listings checked, 2 new, 1 price changes"


def test_the_oldest_pending_request_goes_first(cloud):
    first, second = cloud.add(), cloud.add()
    run_requests.process(cloud, runner=lambda: "ok")
    assert _row(cloud, first["id"])["status"] == "done"
    assert _row(cloud, second["id"])["status"] == "pending"


def test_a_failed_cycle_is_reported_not_raised(cloud):
    cloud.add()
    msg = run_requests.process(cloud, runner=lambda: (_ for _ in ()).throw(CommandError("cycle finished with failed step(s): push")))
    assert "failed" in msg
    row = _row(cloud, 1)
    assert row["status"] == "error" and "failed step(s): push" in row["result"]


def test_an_unexpected_exception_is_reported_with_its_type(cloud):
    cloud.add()

    def runner():
        raise RuntimeError("disk full")

    run_requests.process(cloud, runner=runner)
    assert _row(cloud, 1)["result"] == "RuntimeError: disk full"


def test_a_long_result_is_cut_to_what_the_cloud_accepts(cloud):
    cloud.add()
    run_requests.process(cloud, runner=lambda: "x" * 5000)
    assert len(_row(cloud, 1)["result"]) == run_requests.RESULT_MAX


def test_a_running_crawl_puts_the_request_back_instead_of_failing_it(cloud, monkeypatch):
    cloud.add()
    monkeypatch.setattr(crawl_lock, "is_held", lambda: True)
    msg = run_requests.process(cloud, runner=lambda: pytest.fail("must not start while the lock is held"))
    row = _row(cloud, 1)
    assert "put back to pending" in msg and row["status"] == "pending" and row["started_at"] is None
    assert "Another crawl is running" in row["result"]


def test_two_pollers_cannot_both_claim_one_request(cloud):
    cloud.add()
    assert run_requests.claim(cloud) == 1
    assert run_requests.claim(cloud) is None        # already running: the filtered update matches nothing


def test_a_run_left_running_by_a_dead_laptop_is_closed_but_a_fresh_one_is_not(cloud):
    now = timezone.now()
    stale = cloud.add("running", started_at=(now - timedelta(hours=4)).isoformat())
    fresh = cloud.add("running", started_at=(now - timedelta(minutes=5)).isoformat())
    assert run_requests.recover_stale(cloud, now) == 1
    assert _row(cloud, stale["id"])["status"] == "error"
    assert "stopped before this run finished" in _row(cloud, stale["id"])["result"]
    assert _row(cloud, fresh["id"])["status"] == "running"


def test_a_cycle_closes_the_requests_asked_before_it_started_and_only_those(cloud):
    """Issue #362: with the poll task down, the next scheduled cycle fulfils the request."""
    before = cloud.add()                                   # requested_at 2026-10-04T10:01
    running = cloud.add("running", started_at="2026-10-04T10:02:30+00:00")
    after = cloud.add(requested_at="2026-10-04T12:00:00+00:00")
    started = datetime(2026, 10, 4, 11, tzinfo=UTC)
    assert run_requests.close_covered(cloud, started, "Hakim: 40 listings checked, 2 new, 1 price changes") == 1
    row = _row(cloud, before["id"])
    assert row["status"] == "done" and row["finished_at"]
    assert row["result"] == "Covered by a scheduled run. | Hakim: 40 listings checked, 2 new, 1 price changes"
    assert _row(cloud, running["id"])["status"] == "running"        # the poller's own run: not ours to close
    assert _row(cloud, after["id"])["status"] == "pending"          # asked after the pull: the next run's


# --- run_cycle: what the real runner reports ---------------------------------------------------------

@pytest.mark.django_db
def test_run_cycle_reports_the_run_it_created(monkeypatch):
    def fake_cycle(name, **kw):
        assert name == "cycle" and kw["trigger"] == WatchRun.Trigger.MANUAL
        WatchRun.objects.create(trigger=WatchRun.Trigger.MANUAL, status=WatchRun.Status.OK)

    monkeypatch.setattr(run_requests, "call_command", fake_cycle)
    assert run_requests.run_cycle() == "Run completed (no enabled sites)."


@pytest.mark.django_db
def test_run_cycle_says_so_when_the_crawl_was_skipped(monkeypatch):
    WatchRun.objects.create(trigger=WatchRun.Trigger.MANUAL, status=WatchRun.Status.OK)   # an older run
    monkeypatch.setattr(run_requests, "call_command", lambda *a, **k: None)
    assert "crawl was skipped" in run_requests.run_cycle()


@pytest.mark.django_db
def test_run_cycle_keeps_the_detail_when_a_step_failed(monkeypatch):
    def fake_cycle(name, **kw):
        WatchRun.objects.create(trigger=WatchRun.Trigger.MANUAL, status=WatchRun.Status.PARTIAL)
        raise CommandError("cycle finished with failed step(s): push")

    monkeypatch.setattr(run_requests, "call_command", fake_cycle)
    with pytest.raises(CommandError, match=r"failed step\(s\): push\. Run completed"):
        run_requests.run_cycle()


@pytest.mark.django_db
def test_run_cycle_copies_the_cycles_output_to_the_pollers_log(monkeypatch, capsys):
    """Issue #371: poll.log is the poller's stdout; the cycle's lines land there, not only in the summary."""
    def fake_cycle(name, **kw):
        kw["stdout"].write("== push\n   push failed: ReadError: bad record mac\n")
        WatchRun.objects.create(trigger=WatchRun.Trigger.MANUAL, status=WatchRun.Status.OK)

    monkeypatch.setattr(run_requests, "call_command", fake_cycle)
    run_requests.run_cycle()
    assert "push failed: ReadError: bad record mac" in capsys.readouterr().out


@pytest.mark.django_db
def test_a_failed_step_names_its_error_in_the_request_result(cloud, monkeypatch):
    """Issue #371: the result says why the push failed, not only that it did (the real cycle, a failing push)."""
    from watcher.management.commands import cycle as cycle_command

    class _Client:
        def close(self):
            pass

    def bad_push(*args):
        raise httpx.ReadError("[SSL: SSLV3_ALERT_BAD_RECORD_MAC] ssl/tls alert bad record mac (_ssl.c:2590)")

    monkeypatch.setattr(cycle_command, "is_configured", lambda: True)
    monkeypatch.setattr(cycle_command, "CloudClient", _Client)
    monkeypatch.setattr(cycle_command, "pull", lambda *a: SimpleNamespace(line=lambda: "pulled"))
    monkeypatch.setattr(cycle_command, "push", bad_push)
    monkeypatch.setattr(cycle_command, "call_command", lambda *a, **k: None)   # no crawl: nothing leaves the box
    monkeypatch.setattr(cycle_command, "process_site_requests",
                        lambda *a, **k: SimpleNamespace(processed=[], line=lambda: "none"))
    cloud.add()
    assert run_requests.process(cloud).startswith("request 1 failed")
    row = _row(cloud, 1)
    assert row["status"] == "error"
    assert row["result"].startswith("cycle finished with failed step(s): push (ReadError: [SSL: "
                                    "SSLV3_ALERT_BAD_RECORD_MAC] ssl/tls alert bad record mac")


def test_a_long_error_is_shortened_to_one_line():
    from watcher.management.commands.cycle import _short_error

    assert _short_error(ValueError("a\n  b")) == "ValueError: a b"
    long = _short_error(RuntimeError("x" * 500))
    assert len(long) == 160 and long.endswith("…")


# --- the command ----------------------------------------------------------------------------------------

@pytest.mark.django_db
def test_the_command_needs_the_cloud_configured(settings):
    settings.WATCHER = {**settings.WATCHER, "SUPABASE_URL": "", "SUPABASE_SERVICE_KEY": ""}
    with pytest.raises(CommandError, match="Cloud not configured"):
        call_command("poll_run_requests", stdout=StringIO())


@pytest.mark.django_db
def test_the_command_checks_once_and_prints_what_happened(settings, monkeypatch):
    settings.WATCHER = {**settings.WATCHER, "SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_KEY": "sb_secret_x"}
    monkeypatch.setattr("watcher.management.commands.poll_run_requests.process", lambda client: "request 7 done")
    out = StringIO()
    call_command("poll_run_requests", stdout=out)
    assert "request 7 done" in out.getvalue()


@pytest.mark.django_db
def test_the_command_survives_an_unreachable_cloud(settings, monkeypatch):
    import httpx

    settings.WATCHER = {**settings.WATCHER, "SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_KEY": "sb_secret_x"}

    def boom(client):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr("watcher.management.commands.poll_run_requests.process", boom)
    err = StringIO()
    call_command("poll_run_requests", stdout=StringIO(), stderr=err)       # does not raise: next poll retries
    assert "cloud unreachable" in err.getvalue()
