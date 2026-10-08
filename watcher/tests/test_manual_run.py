"""Durable async worker and Sites-page entry point for manual crawls."""
import json
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.utils import timezone

from watcher.models import ManualRunRequest, Platform, Site, SiteRun, WatchRun
from watcher.services import manual_run
from watcher.services.manual_run import RunResult, is_running, run_now, run_request
from watcher.services.run_log import finish_run, start_run

pytestmark = pytest.mark.django_db


class _FakeProcess:
    pid = 42123


def _spawned():
    return patch("watcher.services.manual_run.subprocess.Popen", return_value=_FakeProcess())


def test_run_now_returns_promptly_after_starting_detached_worker():
    with _spawned() as popen:
        result = run_now(site_name="Hakim")

    request = ManualRunRequest.objects.get()
    assert result.ok is True
    assert "queued" in result.message.lower()
    assert request.status == ManualRunRequest.Status.PENDING
    assert request.site_filter == "Hakim"
    args, kwargs = popen.call_args
    assert args[0][-2:] == ["run_manual_request", str(request.pk)]
    assert kwargs["stdin"] == manual_run.subprocess.DEVNULL
    assert kwargs["stdout"] is not None
    assert "timeout" not in kwargs


def test_run_all_queues_without_a_site_filter():
    with _spawned():
        result = run_now()
    assert result.ok
    assert ManualRunRequest.objects.get().site_filter == ""


def test_only_one_active_manual_request_can_be_queued():
    with _spawned() as popen:
        first = run_now()
        second = run_now()

    assert first.ok
    assert not second.ok
    assert "already queued or running" in second.message
    assert popen.call_count == 1
    assert ManualRunRequest.objects.filter(active_key="active").count() == 1


def test_worker_launch_failure_is_persisted_for_the_ui():
    with patch("watcher.services.manual_run.subprocess.Popen", side_effect=OSError("no process")):
        result = run_now()

    request = ManualRunRequest.objects.get()
    assert not result.ok
    assert request.status == ManualRunRequest.Status.ERROR
    assert request.active_key is None
    assert "no process" in request.error


def test_running_request_claim_is_atomic_and_records_run(monkeypatch):
    request = ManualRunRequest.objects.create(site_filter="Hakim")

    def fake_call_command(name, **kwargs):
        assert name == "run_watch"
        assert kwargs["site"] == "Hakim"
        assert kwargs["trigger"] == WatchRun.Trigger.MANUAL
        run = start_run(trigger=WatchRun.Trigger.MANUAL, site_filter="Hakim")
        Site.objects.create(name="Hakim", base_url="https://h", platform=Platform.TOKKO)
        SiteRun.objects.create(run=run, site_name="Hakim", outcome=SiteRun.Outcome.OK, seen=70)
        finish_run(run)
        ManualRunRequest.objects.filter(pk=request.pk).update(watch_run=run)

    with patch("django.core.management.call_command", side_effect=fake_call_command):
        assert run_request(request.pk) is True
        assert run_request(request.pk) is False  # a duplicate worker cannot claim it twice

    request.refresh_from_db()
    assert request.status == ManualRunRequest.Status.DONE
    assert request.active_key is None
    assert request.worker_pid is not None
    assert request.watch_run.status == WatchRun.Status.OK


def test_worker_exception_closes_request_and_cannot_leave_it_active():
    request = ManualRunRequest.objects.create()
    with patch("django.core.management.call_command", side_effect=RuntimeError("worker boom")):
        assert run_request(request.pk) is False

    request.refresh_from_db()
    assert request.status == ManualRunRequest.Status.ERROR
    assert request.active_key is None
    assert "worker boom" in request.error


def test_recovery_marks_dead_worker_and_its_watch_run_failed():
    request = ManualRunRequest.objects.create(
        status=ManualRunRequest.Status.RUNNING,
        started_at=timezone.now() - timedelta(minutes=1),
        worker_pid=999999999,
    )
    run = start_run(trigger=WatchRun.Trigger.MANUAL)
    request.watch_run = run
    request.save(update_fields=["watch_run"])

    with patch("watcher.services.manual_run.crawl_lock._pid_alive", return_value=False):
        manual_run.recover_requests()

    request.refresh_from_db()
    run.refresh_from_db()
    assert request.status == ManualRunRequest.Status.ERROR
    assert request.active_key is None
    assert "stopped" in request.error.lower()
    assert run.status == WatchRun.Status.FAILED
    assert run.finished_at is not None


def test_is_running_includes_durable_request():
    request = ManualRunRequest.objects.create()
    assert is_running() is True
    request.status = ManualRunRequest.Status.DONE
    request.active_key = None
    request.save(update_fields=["status", "active_key"])
    assert is_running() is False


@pytest.fixture
def site(db):
    return Site.objects.create(name="Hakim", base_url="https://h", platform=Platform.TOKKO)


def test_run_now_view_single_site_reports_queued(admin_client, site):
    with patch("watcher.views.run_now", return_value=RunResult(ok=True, message="Run queued")) as mocked:
        response = admin_client.post("/sites/run/", {"site_id": site.pk}, follow=True)
    assert response.status_code == 200
    mocked.assert_called_once_with(site_name="Hakim")
    assert b"Run queued" in response.content


def test_run_all_view_without_site_id(admin_client, db):
    with patch("watcher.views.run_now", return_value=RunResult(ok=True, message="Run queued")) as mocked:
        response = admin_client.post("/sites/run/", {}, follow=True)
    assert response.status_code == 200
    mocked.assert_called_once_with(site_name=None)


def test_run_now_view_failure_shows_error_message(admin_client, site):
    with patch("watcher.views.run_now", return_value=RunResult(ok=False, message="A run is already queued")):
        response = admin_client.post("/sites/run/", {"site_id": site.pk}, follow=True)
    assert b"already queued" in response.content


def test_run_now_requires_login(client, site):
    response = client.post("/sites/run/", {"site_id": site.pk})
    assert response.status_code == 302
    assert response.url.startswith("/admin/login/")


def test_sites_page_shows_manual_request_status_instead_of_generic_banner(admin_client):
    ManualRunRequest.objects.create()
    response = admin_client.get("/sites/")
    assert b"Latest manual run" in response.content
    assert b"Run queued; waiting for the worker." in response.content
    assert b"A run is already in progress" not in response.content


def test_sites_page_renders_persisted_manual_run_and_results(admin_client, site):
    run = start_run(trigger=WatchRun.Trigger.MANUAL, site_filter=site.name)
    run.sites_total = 1
    run.current_site = site.name
    run.save(update_fields=["sites_total", "current_site"])
    SiteRun.objects.create(
        run=run, site=site, site_name=site.name, outcome=SiteRun.Outcome.OK, seen=70, new_count=2
    )
    manual_request = ManualRunRequest.objects.create(status=ManualRunRequest.Status.RUNNING)
    manual_request.watch_run = run
    manual_request.save(update_fields=["watch_run"])

    response = admin_client.get("/sites/")

    assert b"Latest manual run" in response.content
    assert b"Checking Hakim" in response.content
    assert b"Hakim" in response.content
    assert b"OK" in response.content
    assert b"aria-live=\"polite\"" in response.content
    assert b'title="Run every enabled site now" disabled' in response.content


def test_manual_run_status_endpoint_requires_login(client):
    response = client.get("/sites/run/status/")
    assert response.status_code == 302
    assert response.url.startswith("/admin/login/")


def test_manual_run_status_endpoint_reports_only_run_progress(admin_client, site):
    run = start_run(trigger=WatchRun.Trigger.MANUAL, site_filter=site.name)
    run.sites_total = 3
    run.current_site = site.name
    run.save(update_fields=["sites_total", "current_site"])
    SiteRun.objects.create(
        run=run, site=site, site_name=site.name, outcome=SiteRun.Outcome.OK, seen=70, new_count=2
    )
    manual_request = ManualRunRequest.objects.create(status=ManualRunRequest.Status.RUNNING)
    manual_request.watch_run = run
    manual_request.save(update_fields=["watch_run"])

    response = admin_client.get("/sites/run/status/")
    payload = json.loads(response.content)

    assert response.status_code == 200
    assert response["Cache-Control"] == "no-store"
    assert payload["state"] == "running"
    assert payload["current_site"] == "Hakim"
    assert payload["sites_done"] == 1
    assert payload["sites_total"] == 3
    assert payload["results"] == [{
        "site": "Hakim", "outcome": "OK", "seen": 70, "new": 2,
        "price_changes": 0, "error": "", "note": "",
    }]


def test_manual_run_status_endpoint_is_read_only(admin_client):
    assert admin_client.post("/sites/run/status/").status_code == 405


@pytest.mark.parametrize(
    ("request_status", "run_status", "expected"),
    [
        (ManualRunRequest.Status.PENDING, None, "pending"),
        (ManualRunRequest.Status.RUNNING, None, "running"),
        (ManualRunRequest.Status.DONE, WatchRun.Status.OK, "completed"),
        (ManualRunRequest.Status.DONE, WatchRun.Status.PARTIAL, "partial"),
        (ManualRunRequest.Status.ERROR, WatchRun.Status.FAILED, "error"),
    ],
)
def test_manual_run_status_endpoint_maps_all_terminal_states(
    admin_client, request_status, run_status, expected,
):
    run = None
    if run_status:
        run = WatchRun.objects.create(
            trigger=WatchRun.Trigger.MANUAL, status=run_status,
            finished_at=timezone.now() if run_status != WatchRun.Status.RUNNING else None,
        )
    ManualRunRequest.objects.create(
        status=request_status,
        active_key="active" if request_status in (ManualRunRequest.Status.PENDING,
                                                   ManualRunRequest.Status.RUNNING) else None,
        watch_run=run,
        finished_at=timezone.now() if request_status in (ManualRunRequest.Status.DONE,
                                                          ManualRunRequest.Status.ERROR) else None,
    )

    response = admin_client.get("/sites/run/status/")

    assert response.status_code == 200
    assert json.loads(response.content)["state"] == expected
