"""Manual "Run now" / "Run all" trigger for the Sites page (Prompt #11 Part C).

A synchronous subprocess call to `manage.py run_watch` — deliberately not
Celery/Redis/Channels or any task queue. This is a local single-user tool; a
crawl is a few seconds per site at the rate limit, so blocking the request
until it finishes (with a hard timeout) is the simple, correct approach.
scheduled_run.bat + Task Scheduler remain the mechanism for *automatic*
periodic runs -- this is for on-demand manual checks only.
"""
import re
import subprocess
import sys
import threading
from dataclasses import dataclass

from django.conf import settings

TIMEOUT_SECONDS = 90

# Guards against a second run starting while one is already in flight. A
# plain in-process lock is enough here: this is a single-process local dev
# server, not a multi-worker deployment, and the guard only needs to survive
# for the lifetime of one server process.
_lock = threading.Lock()

_SITE_LINE_RE = re.compile(
    r"\[(?P<name>[^\]]+)\] pages=(?P<pages>\d+) seen=(?P<seen>\d+) "
    r"new=(?P<new>\d+) reactivated=(?P<reactivated>\d+) "
    r"price_changes=(?P<price_changes>\d+) delisted=(?P<delisted>\d+) "
    r"complete=(?P<complete>\w+)"
)
_ANOMALY_LINE_RE = re.compile(r"\[(?P<name>[^\]]+)\] PARSE ANOMALY")
_SKIPPED_LINE_RE = re.compile(r"\[(?P<name>[^\]]+)\] paused \(anomaly\) — skipping")


@dataclass
class RunResult:
    ok: bool
    message: str


def is_running():
    return _lock.locked()


def run_now(site_name=None):
    """Run `manage.py run_watch` synchronously, optionally scoped to one site
    (by name substring, matching --site). Returns a RunResult with a summary
    message suitable for a flash banner. Never raises -- every failure mode
    (already running, timeout, non-zero exit) comes back as ok=False."""
    if not _lock.acquire(blocking=False):
        return RunResult(ok=False, message="A run is already in progress. Try again in a moment.")
    try:
        cmd = [sys.executable, str(settings.BASE_DIR / "manage.py"), "run_watch"]
        if site_name:
            cmd += ["--site", site_name]
        try:
            proc = subprocess.run(
                cmd, cwd=str(settings.BASE_DIR), capture_output=True, text=True,
                timeout=TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            # subprocess.run kills the child on timeout -- nothing left running.
            return RunResult(
                ok=False,
                message=f"Run timed out after {TIMEOUT_SECONDS}s and was stopped. "
                        f"Check the DB or run_watch.log directly.",
            )
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "").strip()[-300:]
            return RunResult(ok=False, message=f"Run failed (exit {proc.returncode}): {tail or 'see server logs'}")
        return RunResult(ok=True, message=_summarize(proc.stdout))
    finally:
        _lock.release()


def _summarize(stdout):
    parts = []
    for m in _SITE_LINE_RE.finditer(stdout):
        parts.append(
            f"{m['name']}: {m['seen']} listings checked, {m['new']} new, "
            f"{m['price_changes']} price changes"
        )
    for m in _ANOMALY_LINE_RE.finditer(stdout):
        parts.append(f"{m['name']}: parse anomaly, paused")
    for m in _SKIPPED_LINE_RE.finditer(stdout):
        parts.append(f"{m['name']}: skipped (already paused)")
    if parts:
        return " | ".join(parts)
    # Format changed, or nothing matched (e.g. no enabled sites) -- fall back
    # to raw output rather than claiming a summary that isn't there.
    tail = stdout.strip()
    return tail[-300:] if tail else "Run completed (no output)."
