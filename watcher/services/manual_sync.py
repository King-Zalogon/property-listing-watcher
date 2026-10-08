"""Manual "Check for new agencies" trigger for the Sites page (Prompt #24 Part B).

Unlike the durable background crawl in `manual_run.py`, these roster actions
remain synchronous subprocess calls to management commands (`sync_roster`,
`approve_candidate`), guarded by an in-process lock and hard timeout. This is a
single-user local tool. Each subprocess persists
RosterCandidate rows itself; the view reads them back for display, so the
parsed summary here is only for the flash banner.

The timeout ceiling is higher than run_watch's because triage crawls each new
candidate (robots + homepage + enumeration at >=5s/request). A fixed --limit
alone could not keep a click within it (Issue #47: one dead host or big catalog
took longer than the whole timeout, and the next click retried the same
candidate), so the command also gets a --budget: it stops cleanly between
candidates and caps each one, leaving time for the rejection logging and the
SUMMARY line. The hard timeout stays as a safety net.
"""
import re
import subprocess
import sys
import threading
from dataclasses import dataclass

from django.conf import settings

from . import crawl_lock, roster_triage

TIMEOUT_SECONDS = 300
DEFAULT_LIMIT = 12
# Worst case within TIMEOUT_SECONDS: ~5s startup + BUDGET_SECONDS (roster fetch
# included) + ~40s for a request in flight at the deadline + up to 60s for the
# `gh` rejection log = ~285s.
BUDGET_SECONDS = 180
# Approve (Issue #50): the re-check gets a larger but still explicit budget
# (a human asked for it). Worst case ~5s startup + 240s + ~40s in-flight request.
APPROVE_BUDGET_SECONDS = roster_triage.APPROVE_BUDGET_SECONDS
APPROVE_TIMEOUT_SECONDS = 300

_lock = threading.Lock()

_RESULT_RE = re.compile(r"^RESULT ok=(?P<ok>[01]) (?P<msg>.*)$", re.M)
_SUMMARY_RE = re.compile(
    r"SUMMARY processed=(?P<processed>\d+) total_new=(?P<total_new>\d+) "
    r"approved=(?P<approved>\d+) rejected=(?P<rejected>\d+) "
    r"needs_review=(?P<needs_review>\d+) github_logged=(?P<github_logged>\d+)"
    r"(?: stopped_early=(?P<stopped_early>[01]))?"
)


@dataclass
class SyncResult:
    ok: bool
    message: str


def is_running():
    return _lock.locked() or crawl_lock.is_held()


def approve_now(candidate_id):
    """Run `manage.py approve_candidate <id>` (Issue #50): time-boxed subprocess
    under the same lock as sync_now, so Approve can't crawl alongside a sync or
    another Approve. Returns (ok, message). Never raises."""
    if not _lock.acquire(blocking=False):
        return False, "A sync or approval is already in progress. Try again in a moment."
    try:
        if crawl_lock.is_held():  # another process (scheduled run, Run now...) is crawling
            return False, f"{crawl_lock.BUSY_MESSAGE}. Try again in a moment."
        cmd = [sys.executable, str(settings.BASE_DIR / "manage.py"), "approve_candidate",
               str(int(candidate_id)), "--budget", str(APPROVE_BUDGET_SECONDS)]
        try:
            proc = subprocess.run(cmd, cwd=str(settings.BASE_DIR), capture_output=True,
                                  text=True, timeout=APPROVE_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            return False, (f"Approval timed out after {APPROVE_TIMEOUT_SECONDS}s and was "
                           f"stopped; the candidate is unchanged. Click Approve again to retry.")
        m = _RESULT_RE.search(proc.stdout or "")
        if m:
            return m.group("ok") == "1", m.group("msg").strip()
        tail = (proc.stderr or proc.stdout or "").strip()[-300:]
        return False, f"Approval failed (exit {proc.returncode}): {tail or 'see server logs'}"
    finally:
        _lock.release()


def sync_now(limit=DEFAULT_LIMIT):
    """Run `manage.py sync_roster --limit N` synchronously. Never raises."""
    if not _lock.acquire(blocking=False):
        return SyncResult(ok=False, message="A sync is already in progress. Try again in a moment.")
    try:
        if crawl_lock.is_held():
            return SyncResult(ok=False, message=f"{crawl_lock.BUSY_MESSAGE}. Try again in a moment.")
        cmd = [sys.executable, str(settings.BASE_DIR / "manage.py"),
               "sync_roster", "--limit", str(limit), "--budget", str(BUDGET_SECONDS)]
        try:
            proc = subprocess.run(
                cmd, cwd=str(settings.BASE_DIR), capture_output=True, text=True,
                timeout=TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            return SyncResult(
                ok=False,
                message=f"Sync timed out after {TIMEOUT_SECONDS}s and was stopped. "
                        f"Partial results (any processed before the timeout) are saved; "
                        f"click again to continue.",
            )
        if proc.returncode == crawl_lock.EXIT_BUSY:  # lost the race for the lock
            return SyncResult(ok=False, message=f"{crawl_lock.BUSY_MESSAGE}. Try again in a moment.")
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "").strip()[-300:]
            return SyncResult(ok=False, message=f"Sync failed (exit {proc.returncode}): {tail or 'see server logs'}")
        return SyncResult(ok=True, message=_summarize(proc.stdout))
    finally:
        _lock.release()


def _summarize(stdout):
    m = _SUMMARY_RE.search(stdout or "")
    if not m:
        tail = (stdout or "").strip()
        return tail[-300:] if tail else "Sync completed (no output)."
    d = m.groupdict()
    left = int(d["total_new"]) - int(d["processed"])
    msg = (f"Checked {d['processed']} new candidate(s): "
           f"{d['approved']} approved & enabled, {d['needs_review']} need review, "
           f"{d['rejected']} rejected")
    if int(d["github_logged"]):
        msg += f" ({d['github_logged']} logged to the public triage issue)"
    if left > 0:
        if d["stopped_early"] == "1":
            msg += f". Stopped at the {BUDGET_SECONDS}s time limit"
        msg += f". {left} more not yet processed — click again to continue."
    return msg + "."
