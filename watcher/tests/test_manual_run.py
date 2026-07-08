"""Prompt #11 Part C: the Sites page "Run now" / "Run all" manual trigger.

Unit tests exercise services.manual_run.run_now directly (subprocess.run
mocked -- never trigger a real crawl in the test suite). Integration tests
exercise the view/URL wiring (run_now itself mocked there, since the
subprocess-level behavior is already covered by the unit tests).
"""
import subprocess
from unittest.mock import patch

import pytest
from django.core.management import call_command

from watcher.models import Platform, Site
from watcher.services import manual_run
from watcher.services.manual_run import RunResult, is_running, run_now


class _FakeCompleted:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout = stdout
        self.returncode = returncode
        self.stderr = stderr


SAMPLE_STDOUT = (
    "FX: 1 USD = 1200 ARS [dolarapi/blue]\n"
    "[Hakim] pages=2 seen=70 new=0 reactivated=0 price_changes=0 delisted=0 complete=True\n"
    "match alerts sent: 0\n"
    "health alerts: no change\n"
)


# --- unit: services.manual_run -----------------------------------------------

def test_run_now_success_summarizes_site_line():
    with patch("watcher.services.manual_run.subprocess.run", return_value=_FakeCompleted(stdout=SAMPLE_STDOUT)) as m:
        result = run_now(site_name="Hakim")
    assert result.ok is True
    assert "Hakim: 70 listings checked, 0 new, 0 price changes" in result.message
    args = m.call_args[0][0]
    assert "run_watch" in args
    assert "--site" in args and "Hakim" in args


def test_run_now_all_sites_omits_site_flag():
    with patch("watcher.services.manual_run.subprocess.run", return_value=_FakeCompleted(stdout=SAMPLE_STDOUT)) as m:
        run_now(site_name=None)
    args = m.call_args[0][0]
    assert "--site" not in args


def test_run_now_nonzero_exit_is_failure():
    with patch("watcher.services.manual_run.subprocess.run",
               return_value=_FakeCompleted(stdout="", stderr="boom", returncode=1)):
        result = run_now()
    assert result.ok is False
    assert "exit 1" in result.message
    assert "boom" in result.message


def test_run_now_timeout_is_reported_not_raised():
    with patch("watcher.services.manual_run.subprocess.run",
               side_effect=subprocess.TimeoutExpired(cmd="run_watch", timeout=90)):
        result = run_now()
    assert result.ok is False
    assert "timed out" in result.message
    assert "90" in result.message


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
    with patch("watcher.services.manual_run.subprocess.run", return_value=_FakeCompleted(stdout=SAMPLE_STDOUT)):
        run_now()
    assert is_running() is False


def test_summarize_falls_back_to_raw_output_when_format_unrecognized():
    msg = manual_run._summarize("some unexpected output format")
    assert "some unexpected output format" in msg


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
