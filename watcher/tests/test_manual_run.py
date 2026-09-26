"""Prompt #11 Part C: the Sites page "Run now" / "Run all" manual trigger.

Unit tests exercise services.manual_run.run_now directly (subprocess.run
mocked -- never trigger a real crawl in the test suite). Integration tests
exercise the view/URL wiring (run_now itself mocked there, since the
subprocess-level behavior is already covered by the unit tests).
"""
import subprocess
from unittest.mock import patch

import pytest

from watcher.models import Platform, Site, SiteRun, WatchRun
from watcher.services import manual_run
from watcher.services.manual_run import RunResult, is_running, run_now
from watcher.services.run_log import finish_run, start_run


class _FakeCompleted:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout = stdout
        self.returncode = returncode
        self.stderr = stderr


def _child_records_run(outcome=SiteRun.Outcome.OK, status_error=""):
    """subprocess.run stand-in that does what the real run_watch child does:
    record a manual WatchRun with one SiteRun, then exit 0."""
    def fake_run(cmd, **kwargs):
        site, _ = Site.objects.get_or_create(name="Hakim", base_url="https://h",
                                             platform=Platform.TOKKO)
        run = start_run(trigger=WatchRun.Trigger.MANUAL)
        SiteRun.objects.create(run=run, site=site, site_name="Hakim", outcome=outcome,
                               pages_fetched=2, seen=70)
        finish_run(run, error=status_error)
        return _FakeCompleted(stdout="(output format is irrelevant now)")
    return fake_run


# --- unit: services.manual_run -----------------------------------------------

pytestmark = pytest.mark.django_db


def test_run_now_success_summarizes_recorded_run():
    with patch("watcher.services.manual_run.subprocess.run", side_effect=_child_records_run()) as m:
        result = run_now(site_name="Hakim")
    assert result.ok is True
    assert "Hakim: 70 listings checked, 0 new, 0 price changes" in result.message
    args = m.call_args[0][0]
    assert "run_watch" in args
    assert "--site" in args and "Hakim" in args
    assert args[args.index("--trigger") + 1] == "manual"


def test_run_now_all_sites_omits_site_flag():
    with patch("watcher.services.manual_run.subprocess.run", side_effect=_child_records_run()) as m:
        run_now(site_name=None)
    args = m.call_args[0][0]
    assert "--site" not in args


def test_run_now_reports_anomaly_from_run_record():
    with patch("watcher.services.manual_run.subprocess.run",
               side_effect=_child_records_run(outcome=SiteRun.Outcome.ANOMALY)):
        result = run_now()
    assert "Hakim: parse anomaly, paused" in result.message


def test_run_now_failed_run_is_not_ok():
    with patch("watcher.services.manual_run.subprocess.run",
               side_effect=_child_records_run(status_error="RuntimeError: boom")):
        result = run_now()
    assert result.ok is False
    assert "boom" in result.message


def test_run_now_nonzero_exit_is_failure():
    with patch("watcher.services.manual_run.subprocess.run",
               return_value=_FakeCompleted(stdout="", stderr="boom", returncode=1)):
        result = run_now()
    assert result.ok is False
    assert "exit 1" in result.message
    assert "boom" in result.message


def test_run_now_timeout_is_reported_and_closes_the_run_record():
    def slow_child(cmd, **kwargs):
        start_run(trigger=WatchRun.Trigger.MANUAL)  # child starts, then is killed
        raise subprocess.TimeoutExpired(cmd="run_watch", timeout=90)

    with patch("watcher.services.manual_run.subprocess.run", side_effect=slow_child):
        result = run_now()
    assert result.ok is False
    assert "timed out" in result.message
    assert "90" in result.message
    run = WatchRun.objects.get()
    assert run.status == WatchRun.Status.FAILED
    assert "Timed out" in run.error


def test_run_now_already_running_skips_subprocess():
    assert manual_run._lock.acquire(blocking=False)
    try:
        assert is_running() is True
        with patch("watcher.services.manual_run.subprocess.run") as m:
            result = run_now()
        m.assert_not_called()
        assert result.ok is False
        assert "already in progress" in result.message
    finally:
        manual_run._lock.release()


def test_run_now_releases_lock_after_completion():
    with patch("watcher.services.manual_run.subprocess.run", side_effect=_child_records_run()):
        run_now()
    assert is_running() is False


def test_run_now_without_a_run_record_falls_back_to_output_tail():
    # e.g. a child from an older checkout that doesn't record runs yet.
    with patch("watcher.services.manual_run.subprocess.run",
               return_value=_FakeCompleted(stdout="some unexpected output format")):
        result = run_now()
    assert result.ok is True
    assert "some unexpected output format" in result.message


# --- integration: view/URL wiring (run_now mocked) --------------------------

@pytest.fixture
def site(db):
    return Site.objects.create(name="Hakim", base_url="https://h", platform=Platform.TOKKO)


def test_run_now_view_single_site_success(admin_client, site):
    with patch("watcher.views.run_now", return_value=RunResult(ok=True, message="70 listings checked, 0 new")) as m:
        resp = admin_client.post("/sites/run/", {"site_id": site.pk}, follow=True)
    assert resp.status_code == 200
    m.assert_called_once_with(site_name="Hakim")
    assert b"70 listings checked" in resp.content


def test_run_all_view_no_site_id(admin_client, db):
    with patch("watcher.views.run_now", return_value=RunResult(ok=True, message="ok")) as m:
        resp = admin_client.post("/sites/run/", {}, follow=True)
    assert resp.status_code == 200
    m.assert_called_once_with(site_name=None)


def test_run_now_view_failure_shows_error_message(admin_client, site):
    with patch("watcher.views.run_now", return_value=RunResult(ok=False, message="A run is already in progress. Try again in a moment.")):
        resp = admin_client.post("/sites/run/", {"site_id": site.pk}, follow=True)
    assert b"already in progress" in resp.content


def test_run_now_requires_login(client, site):
    resp = client.post("/sites/run/", {"site_id": site.pk})
    assert resp.status_code == 302
    assert resp.url.startswith("/admin/login/")


def test_sites_page_shows_run_in_progress_banner(admin_client, db):
    with patch("watcher.views.is_running", return_value=True):
        resp = admin_client.get("/sites/")
    assert b"A run is already in progress" in resp.content
