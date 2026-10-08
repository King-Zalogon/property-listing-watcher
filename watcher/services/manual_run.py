"""Durable handoff for local Sites-page crawls.

The web request only stores a request and starts a detached management-command
worker. The worker and scheduled/CLI crawls still serialize through crawl_lock.
"""
import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from ..models import ManualRunRequest, WatchRun
from . import crawl_lock
from .run_log import finish_run

PENDING_START_GRACE = timedelta(seconds=20)


@dataclass
class RunResult:
    ok: bool
    message: str
    request: ManualRunRequest | None = None


def is_running():
    recover_requests()
    return (ManualRunRequest.objects.filter(
        status__in=[ManualRunRequest.Status.PENDING, ManualRunRequest.Status.RUNNING]
    ).exists() or crawl_lock.is_held())


def _worker_command(request_id):
    return [sys.executable, str(settings.BASE_DIR / "manage.py"), "run_manual_request", str(request_id)]


def _spawn_worker(request):
    """Start a detached worker. Output goes to the same local operator log as scheduled runs."""
    flags = 0
    kwargs = {}
    if os.name == "nt":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
        kwargs["creationflags"] = flags
    else:
        kwargs["start_new_session"] = True

    log_path = settings.BASE_DIR / "run_watch.log"
    try:
        with log_path.open("a", encoding="utf-8") as log_file:
            proc = subprocess.Popen(
                _worker_command(request.pk),
                cwd=str(settings.BASE_DIR),
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                close_fds=True,
                **kwargs,
            )
    except OSError as exc:
        _finish_request(request.pk, error=f"Could not start the crawl worker: {exc}")
        return False
    ManualRunRequest.objects.filter(
        pk=request.pk, status=ManualRunRequest.Status.PENDING
    ).update(worker_pid=proc.pid)
    return proc.pid > 0


def _finish_request(request_id, *, error=""):
    now = timezone.now()
    status = ManualRunRequest.Status.ERROR if error else ManualRunRequest.Status.DONE
    ManualRunRequest.objects.filter(
        pk=request_id,
        status__in=[ManualRunRequest.Status.PENDING, ManualRunRequest.Status.RUNNING],
    ).update(status=status, active_key=None, finished_at=now, error=error)
    request = ManualRunRequest.objects.filter(pk=request_id).select_related("watch_run").first()
    if error and request:
        run = request.watch_run
        if run is None and request.started_at:
            run = WatchRun.objects.filter(
                trigger=WatchRun.Trigger.MANUAL,
                site_filter=request.site_filter,
                started_at__gte=request.started_at,
                status=WatchRun.Status.RUNNING,
            ).order_by("-started_at", "-id").first()
        if run and run.status == WatchRun.Status.RUNNING:
            finish_run(run, error=error)


def recover_requests(now=None):
    """Close dead workers and restart requests stranded before worker claim."""
    now = now or timezone.now()
    active = ManualRunRequest.objects.filter(
        status__in=[ManualRunRequest.Status.PENDING, ManualRunRequest.Status.RUNNING]
    ).order_by("requested_at")
    for request in active:
        if request.status == ManualRunRequest.Status.PENDING:
            if request.worker_pid:
                if not crawl_lock._pid_alive(request.worker_pid):
                    _finish_request(request.pk, error="The crawl worker stopped before it could start.")
                continue
            if now - request.requested_at >= PENDING_START_GRACE:
                _spawn_worker(request)
            continue
        if request.worker_pid and not crawl_lock._pid_alive(request.worker_pid):
            _finish_request(request.pk, error="The crawl worker stopped before completing this run.")


def run_now(site_name=None):
    """Queue a local manual crawl and return without waiting for the crawl."""
    if crawl_lock.is_held():
        return RunResult(ok=False, message=f"{crawl_lock.BUSY_MESSAGE}. Try again in a moment.")
    try:
        with transaction.atomic():
            request = ManualRunRequest.objects.create(site_filter=site_name or "")
    except IntegrityError:
        return RunResult(ok=False, message="A manual run is already queued or running. Try again later.")

    if not _spawn_worker(request):
        request.refresh_from_db()
        return RunResult(ok=False, message=request.error, request=request)
    return RunResult(ok=True, message="Run queued. Refresh this page to see its status.", request=request)


def run_request(request_id):
    """Atomically claim and execute a persisted manual run request."""
    now = timezone.now()
    claimed = ManualRunRequest.objects.filter(
        pk=request_id, status=ManualRunRequest.Status.PENDING
    ).update(status=ManualRunRequest.Status.RUNNING, started_at=now, worker_pid=os.getpid())
    if not claimed:
        return False

    request = ManualRunRequest.objects.get(pk=request_id)
    if crawl_lock.is_held():
        _finish_request(request_id, error=f"{crawl_lock.BUSY_MESSAGE}; the manual run was not started.")
        return False
    from django.core.management import call_command

    try:
        call_command(
            "run_watch",
            site=request.site_filter or None,
            trigger=WatchRun.Trigger.MANUAL,
            manual_request_id=request.pk,
        )
    except BaseException as exc:
        _finish_request(request_id, error=f"{type(exc).__name__}: {exc}")
        return False

    request.refresh_from_db()
    run = request.watch_run
    if run is None:
        _finish_request(request_id, error="The crawl worker exited without recording a run.")
        return False
    if run.status == WatchRun.Status.FAILED:
        _finish_request(request_id, error=run.error or "The crawl failed.")
        return False
    _finish_request(request_id)
    return True
