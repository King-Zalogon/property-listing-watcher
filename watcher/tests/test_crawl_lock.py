"""Issue #58: cross-process crawl lock (politeness: one crawl at a time)."""
import json
import subprocess
import sys
import textwrap
import time
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.core.management import call_command

from watcher.models import RosterCandidate, WatchRun
from watcher.services import crawl_lock, manual_run, manual_sync


def _write_lock(pid, started=None, label="other"):
    crawl_lock.lock_path().write_text(json.dumps(
        {"pid": pid, "started": started or time.time(), "label": label}))


def _dead_pid():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def test_second_holder_is_refused_and_lock_released():
    with crawl_lock.hold("a"):
        assert crawl_lock.is_held()
        # same process, different thread of control (simulated by clearing depth)
        crawl_lock._local.depth = 0
        try:
            with pytest.raises(crawl_lock.CrawlBusy):
                with crawl_lock.hold("b"):
                    pass
        finally:
            crawl_lock._local.depth = 1
    assert not crawl_lock.is_held()
    assert not crawl_lock.lock_path().exists()


def test_reentrant_in_same_thread():
    with crawl_lock.hold("outer"):
        with crawl_lock.hold("inner"):
            assert crawl_lock.is_held()
        assert crawl_lock.is_held()  # inner exit must not release the outer hold
    assert not crawl_lock.is_held()


def test_excluded_across_processes():
    """A real second process cannot take the lock while we hold it, and can after."""
    code = textwrap.dedent("""
        import os, sys, django
        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
        django.setup()
        from watcher.services import crawl_lock
        try:
            with crawl_lock.hold("child"):
                print("ACQUIRED")
        except crawl_lock.CrawlBusy:
            print("BUSY")
    """)

    def child():
        return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                              timeout=60).stdout.strip()

    with crawl_lock.hold("parent"):
        assert child() == "BUSY"
    assert child() == "ACQUIRED"


def test_stale_lock_dead_pid_is_taken_over(caplog):
    _write_lock(_dead_pid())
    assert not crawl_lock.is_held()
    with caplog.at_level("WARNING"), crawl_lock.hold("new"):
        assert crawl_lock.current_holder()["label"] == "new"
    assert "stale crawl lock" in caplog.text


def _age_heartbeat(seconds):
    import os
    t = time.time() - seconds
    os.utime(crawl_lock.lock_path(), (t, t))


def test_live_holder_with_fresh_heartbeat_is_never_taken_over():
    """Issue #61: `started` hours ago must not matter while the heartbeat is fresh."""
    import os
    _write_lock(os.getpid(), started=time.time() - 10 * 60 * 60)
    with pytest.raises(crawl_lock.CrawlBusy):
        with crawl_lock.hold("new"):
            pass
    assert crawl_lock.is_held()


def test_live_holder_with_silent_heartbeat_is_taken_over_with_warning(caplog):
    import os
    _write_lock(os.getpid())
    _age_heartbeat(crawl_lock.HEARTBEAT_STALE_SECONDS + 10)
    assert not crawl_lock.is_held()
    with caplog.at_level("WARNING"), crawl_lock.hold("new"):
        assert crawl_lock.current_holder()["label"] == "new"
    assert "LIVE process" in caplog.text


def test_heartbeat_keeps_a_long_crawl_alive():
    with crawl_lock.hold("long"):
        _age_heartbeat(crawl_lock.HEARTBEAT_STALE_SECONDS + 10)
        assert not crawl_lock.is_held()  # would be taken over...
        crawl_lock.heartbeat(force=True)  # ...but one beat revives it
        assert crawl_lock.is_held()


def test_heartbeat_is_throttled():
    import os
    with crawl_lock.hold("long"):
        _age_heartbeat(100)
        before = os.stat(crawl_lock.lock_path()).st_mtime
        crawl_lock.heartbeat()  # inside the interval since acquire: no touch
        assert os.stat(crawl_lock.lock_path()).st_mtime == before


def test_heartbeat_ignores_lock_owned_by_another_pid():
    import os
    with crawl_lock.hold("mine"):
        _write_lock(_dead_pid() + 1, label="taken over")
        _age_heartbeat(100)
        before = os.stat(crawl_lock.lock_path()).st_mtime
        crawl_lock.heartbeat(force=True)
        assert os.stat(crawl_lock.lock_path()).st_mtime == before
        crawl_lock._local.depth = 1
    # our release must also leave the other holder's lock alone
    assert crawl_lock.lock_path().exists()


def test_heartbeat_outside_a_hold_is_a_noop():
    crawl_lock.heartbeat(force=True)
    assert not crawl_lock.lock_path().exists()


def test_fetcher_get_heartbeats():
    import httpx

    from watcher.fetch.fetcher import Fetcher
    fetcher = Fetcher("test-agent", delay_seconds=0)
    fetcher._client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    with patch.object(crawl_lock, "heartbeat") as beat:
        fetcher.get("https://example.test/")
    assert beat.call_count >= 1


def test_live_recent_lock_is_respected():
    import os
    _write_lock(os.getpid())
    with pytest.raises(crawl_lock.CrawlBusy):
        with crawl_lock.hold("new"):
            pass


def test_wait_acquires_once_holder_releases():
    import os
    import threading
    _write_lock(os.getpid())
    threading.Timer(0.3, lambda: crawl_lock.lock_path().unlink()).start()
    with crawl_lock.hold("waiter", wait=5, poll=0.1):
        assert crawl_lock.current_holder()["label"] == "waiter"


def test_garbage_lock_file_recovers_by_age():
    import os
    crawl_lock.lock_path().write_text("{not json")
    assert crawl_lock.is_held()  # just written: give the writer a moment
    old = time.time() - 120
    os.utime(crawl_lock.lock_path(), (old, old))
    assert not crawl_lock.is_held()


# --- commands ---------------------------------------------------------------

def _hold_elsewhere():
    import os
    _write_lock(os.getpid(), label="someone else")


@pytest.mark.django_db
def test_run_watch_refused_when_busy_leaves_no_run_record():
    _hold_elsewhere()
    err = StringIO()
    with pytest.raises(SystemExit) as e:
        call_command("run_watch", "--no-fx", stderr=err)
    assert e.value.code == crawl_lock.EXIT_BUSY
    assert "CRAWL_BUSY" in err.getvalue()
    assert WatchRun.objects.count() == 0


@pytest.mark.django_db
def test_scheduled_run_watch_waits_then_skips():
    _hold_elsewhere()
    out = StringIO()
    with patch.object(crawl_lock, "SCHEDULED_WAIT_SECONDS", 0):
        call_command("run_watch", "--no-fx", "--trigger", "scheduled", stdout=out)
    assert "Skipping this scheduled crawl" in out.getvalue()
    assert WatchRun.objects.count() == 0


@pytest.mark.django_db
def test_run_watch_holds_the_lock_while_crawling():
    seen = []
    with patch("watcher.management.commands.run_watch.Command._handle",
               lambda self, run, options: seen.append(crawl_lock.is_held())):
        call_command("run_watch", "--no-fx")
    assert seen == [True]
    assert not crawl_lock.is_held()


@pytest.mark.django_db
def test_sync_roster_refused_when_busy():
    _hold_elsewhere()
    with patch("watcher.management.commands.sync_roster.sync_roster") as sync:
        with pytest.raises(SystemExit) as e:
            call_command("sync_roster", stderr=StringIO())
    assert e.value.code == crawl_lock.EXIT_BUSY
    sync.assert_not_called()


@pytest.mark.django_db
def test_add_site_refused_when_busy_without_fetching():
    """Issue #60."""
    _hold_elsewhere()
    err = StringIO()
    with patch("watcher.management.commands.add_site.build_fetcher") as build:
        with pytest.raises(SystemExit) as e:
            call_command("add_site", "https://busy.example", stderr=err)
    assert e.value.code == crawl_lock.EXIT_BUSY
    assert "CRAWL_BUSY" in err.getvalue()
    build.assert_not_called()


@pytest.mark.django_db
def test_add_site_holds_the_lock_while_fetching():
    seen = []
    with patch("watcher.management.commands.add_site.Command._onboard",
               lambda self, base_url, options: seen.append(crawl_lock.is_held())):
        call_command("add_site", "https://x.example")
    assert seen == [True]
    assert not crawl_lock.is_held()


@pytest.mark.django_db
def test_add_sites_batch_refused_when_busy_without_fetching(tmp_path):
    """Issue #70."""
    _hold_elsewhere()
    cfg = tmp_path / "batch.yaml"
    cfg.write_text("- {name: X, url: 'https://busy.example'}\n", encoding="utf-8")
    err = StringIO()
    with patch("watcher.management.commands.add_sites_batch.build_fetcher") as build:
        with pytest.raises(SystemExit) as e:
            call_command("add_sites_batch", config=str(cfg), stderr=err)
    assert e.value.code == crawl_lock.EXIT_BUSY
    assert "CRAWL_BUSY" in err.getvalue()
    build.assert_not_called()


@pytest.mark.django_db
def test_add_sites_batch_holds_the_lock_while_running(tmp_path):
    cfg = tmp_path / "batch.yaml"
    cfg.write_text("[]\n", encoding="utf-8")
    seen = []
    with patch("watcher.management.commands.add_sites_batch.Command._run",
               lambda self, candidates, auto_approve: seen.append(crawl_lock.is_held()) or []):
        call_command("add_sites_batch", config=str(cfg), stdout=StringIO())
    assert seen == [True]
    assert not crawl_lock.is_held()


@pytest.mark.django_db
def test_sync_agencies_refused_when_busy_without_dry_running():
    """Issue #60."""
    _hold_elsewhere()
    err = StringIO()
    mod = "watcher.management.commands.sync_agencies"
    with patch(f"{mod}.fetch_public_list", return_value={"https://new.example"}), \
            patch(f"{mod}.call_command") as inner:
        with pytest.raises(SystemExit) as e:
            call_command("sync_agencies", stderr=err)
    assert e.value.code == crawl_lock.EXIT_BUSY
    assert "CRAWL_BUSY" in err.getvalue()
    inner.assert_not_called()


@pytest.mark.django_db
def test_sync_agencies_holds_the_lock_across_nested_add_site():
    seen = []

    def nested(name, *a, **kw):
        seen.append(crawl_lock.is_held())
        with crawl_lock.hold("add_site"):  # what the real nested command does
            pass
        seen.append(crawl_lock.is_held())  # still held by sync_agencies

    mod = "watcher.management.commands.sync_agencies"
    with patch(f"{mod}.fetch_public_list", return_value={"https://new.example"}), \
            patch(f"{mod}.call_command", nested):
        call_command("sync_agencies", "--delay", "0", stdout=StringIO())
    assert seen == [True, True]
    assert not crawl_lock.is_held()


@pytest.mark.django_db
def test_sync_agencies_push_new_does_not_need_the_lock():
    _hold_elsewhere()
    mod = "watcher.management.commands.sync_agencies"
    with patch(f"{mod}.fetch_public_list", return_value=set()), \
            patch(f"{mod}.open_public_list_pr", return_value=None):
        call_command("sync_agencies", "--push-new", stdout=StringIO())


@pytest.mark.django_db
def test_approve_candidate_busy_reports_result_line():
    cand = RosterCandidate.objects.create(url="https://x.example", status="needs_review")
    _hold_elsewhere()
    out = StringIO()
    with patch("watcher.management.commands.approve_candidate.approve_candidate") as appr:
        call_command("approve_candidate", str(cand.pk), stdout=out)
    assert out.getvalue().startswith("RESULT ok=0 A crawl is already in progress")
    appr.assert_not_called()


@pytest.mark.django_db
def test_cycle_skips_crawl_when_busy_but_still_succeeds():
    _hold_elsewhere()
    out = StringIO()
    with patch("watcher.management.commands.cycle.call_command") as crawl:
        call_command("cycle", "--no-cloud", stdout=out)
    crawl.assert_not_called()
    assert "Skipping site requests and crawl this cycle" in out.getvalue()


@pytest.mark.django_db
def test_cycle_holds_lock_across_nested_run_watch():
    def nested(name, *a, **kw):
        assert crawl_lock.is_held()
        with crawl_lock.hold("run_watch"):  # what the real nested command does
            pass
        assert crawl_lock.is_held()  # still held by cycle
    with patch("watcher.management.commands.cycle.call_command", nested):
        call_command("cycle", "--no-cloud", stdout=StringIO())
    assert not crawl_lock.is_held()


@pytest.mark.parametrize("extra_args, expected", [((), 5), (("--request-limit", "20"), 20)])
def test_cycle_passes_default_or_selected_request_limit(monkeypatch, extra_args, expected):
    from django.core.management import call_command

    from watcher.management.commands import cycle as cycle_command

    class _Client:
        def close(self):
            pass

    class _Sync:
        def line(self):
            return "sync ok"

    client = _Client()
    limits = []
    monkeypatch.setattr(cycle_command, "is_configured", lambda: True)
    monkeypatch.setattr(cycle_command, "CloudClient", lambda: client)
    monkeypatch.setattr(cycle_command.preflight, "require_migrated", lambda: None)
    monkeypatch.setattr(cycle_command, "pull", lambda *args: _Sync())
    monkeypatch.setattr(cycle_command, "push", lambda *args: _Sync())

    def process_requests(_client, *, limit):
        assert crawl_lock.is_held()
        limits.append(limit)
        return SimpleNamespace(processed=[], line=lambda: "site requests: none pending")

    monkeypatch.setattr(cycle_command, "process_site_requests", process_requests)

    call_command("cycle", "--no-crawl", *extra_args, stdout=StringIO())
    assert limits == [expected]


@pytest.mark.parametrize("limit", [0, -1, 21])
def test_cycle_rejects_out_of_range_request_limit_before_cloud_access(monkeypatch, limit):
    from django.core.management import CommandError, call_command

    from watcher.management.commands import cycle as cycle_command

    monkeypatch.setattr(cycle_command, "is_configured", lambda: pytest.fail("must validate first"))
    monkeypatch.setattr(cycle_command, "CloudClient", lambda: pytest.fail("must validate first"))
    monkeypatch.setattr(cycle_command.preflight, "require_migrated", lambda: pytest.fail("must validate first"))
    with pytest.raises(CommandError, match="--request-limit must be between 1 and 20"):
        call_command("cycle", "--request-limit", str(limit), stdout=StringIO())


# --- in-app wrappers --------------------------------------------------------

@pytest.mark.django_db
def test_run_now_refuses_when_lock_held_by_another_process():
    _hold_elsewhere()
    with patch("subprocess.run") as run:
        r = manual_run.run_now()
    assert not r.ok and "already in progress" in r.message
    run.assert_not_called()
    assert manual_run.is_running()


@pytest.mark.django_db
def test_run_now_maps_busy_exit_code():
    request = manual_run.ManualRunRequest.objects.create()
    _hold_elsewhere()
    assert manual_run.run_request(request.pk) is False
    request.refresh_from_db()
    assert request.status == manual_run.ManualRunRequest.Status.ERROR
    assert "already in progress" in request.error


def test_sync_and_approve_refuse_when_lock_held():
    _hold_elsewhere()
    with patch("subprocess.run") as run:
        assert "already in progress" in manual_sync.sync_now().message
        ok, msg = manual_sync.approve_now(1)
    assert not ok and "already in progress" in msg
    run.assert_not_called()
    assert manual_sync.is_running()


def test_sync_maps_busy_exit_code():
    class P:
        returncode, stdout, stderr = crawl_lock.EXIT_BUSY, "", ""
    with patch("subprocess.run", return_value=P()):
        assert "already in progress" in manual_sync.sync_now().message
