"""Manual "Run now" / "Run all" trigger for the Sites page (Prompt #11 Part C).

A synchronous subprocess call to `manage.py run_watch` — deliberately not
Celery/Redis/Channels or any task queue. This is a local single-user tool; a
crawl is a few seconds per site at the rate limit, so blocking the request
until it finishes (with a hard timeout) is the simple, correct approach.
scheduled_run.bat + Task Scheduler remain the mechanism for *automatic*
periodic runs -- this is for on-demand manual checks only.
"""
import subprocess
import sys
import threading
from dataclasses import dataclass

from django.conf import settings
from django.utils import timezone

from ..models import WatchRun
from . import crawl_lock
from .run_log import finish_run, summarize

TIMEOUT_SECONDS = 90

# Guards against a second run starting while one is already in flight. A
# plain in-process lock is enough here: this is a single-process local dev
# server, not a multi-worker deployment, and the guard only needs to survive
# for the lifetime of one server process.
_lock = threading.Lock()


@dataclass
class RunResult:
    ok: bool
    message: str


def is_running():
    return _lock.locked() or crawl_lock.is_held()


def run_now(site_name=None):
    """Run `manage.py run_watch` synchronously, optionally scoped to one site
    (by name substring, matching --site). Returns a RunResult with a summary
    message suitable for a flash banner. Never raises -- every failure mode
    (already running, timeout, non-zero exit) comes back as ok=False."""
    if not _lock.acquire(blocking=False):
        return RunResult(ok=False, message="A run is already in progress. Try again in a moment.")
    try:
        if crawl_lock.is_held():  # another process (scheduled run, sync...) is crawling
            return RunResult(ok=False, message=f"{crawl_lock.BUSY_MESSAGE}. Try again in a moment.")
        cmd = [sys.executable, str(settings.BASE_DIR / "manage.py"), "run_watch",
               "--trigger", WatchRun.Trigger.MANUAL]
        started = timezone.now()
        if site_name:
            cmd += ["--site", site_name]
        try:
            proc = subprocess.run(
                cmd, cwd=str(settings.BASE_DIR), capture_output=True, text=True,
                timeout=TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            # subprocess.run kills the child on timeout -- nothing left running,
            # but the killed child could not close its own run record.
            for run in WatchRun.objects.filter(trigger=WatchRun.Trigger.MANUAL,
                                               status=WatchRun.Status.RUNNING,
                                               started_at__gte=started):
                finish_run(run, error=f"Timed out after {TIMEOUT_SECONDS}s (stopped from the app).")
            return RunResult(
                ok=False,
                message=f"Run timed out after {TIMEOUT_SECONDS}s and was stopped. "
                        f"Check the DB or run_watch.log directly.",
            )
        if proc.returncode == crawl_lock.EXIT_BUSY:  # lost the race for the lock
            return RunResult(ok=False, message=f"{crawl_lock.BUSY_MESSAGE}. Try again in a moment.")
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "").strip()[-300:]
            return RunResult(ok=False, message=f"Run failed (exit {proc.returncode}): {tail or 'see server logs'}")
        # The subprocess recorded its own WatchRun; report from that rather
        # than parsing stdout (whose format is free to change).
        run = (WatchRun.objects.filter(trigger=WatchRun.Trigger.MANUAL, started_at__gte=started)
               .first())
        if run is None:
            tail = (proc.stdout or "").strip()[-300:]
            return RunResult(ok=True, message=tail or "Run completed (no output).")
        return RunResult(ok=run.status != WatchRun.Status.FAILED, message=summarize(run))
    finally:
        _lock.release()

