"""Run requests from the web viewer's "Run now" button (Issue #125).

The browser cannot start anything on the laptop, so it inserts a ``run_requests`` row (pending). The
laptop's poller (``manage.py poll_run_requests``, scheduled every few minutes or left running) calls
:func:`process` which:

  1. stamps ``sync_meta.last_poll_at`` so the web can tell whether the laptop is alive,
  2. closes a request left ``running`` by a laptop that died,
  3. claims the oldest pending request (a PATCH filtered on ``status=pending``, so two pollers can
     never both run it),
  4. runs one full cycle (pull web edits incl. the filters, site requests, crawl, push) and writes
     the outcome back. A crawl already in progress puts the request back to pending instead of
     failing it, and every politeness rule of the cycle applies unchanged.
"""
import sys
from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from ..models import WatchRun
from ..services import crawl_lock
from ..services.run_log import summarize

STALE_RUNNING = timedelta(hours=3)   # a full cycle over every site takes well under this
RESULT_MAX = 600                     # the cloud column's CHECK


def _now_iso():
    return timezone.now().isoformat()


def heartbeat(client):
    """Tell the web the laptop is alive (read back as 'laptop last checked in ...')."""
    now = _now_iso()
    client.upsert("sync_meta", [{"key": "last_poll_at", "value": now, "updated_at": now}], on_conflict="key")


def recover_stale(client, now=None):
    """Close requests stuck ``running`` because the laptop stopped mid-run."""
    cutoff = ((now or timezone.now()) - STALE_RUNNING).isoformat()
    stale = client.update(
        "run_requests", {"status": "eq.running", "started_at": f"lt.{cutoff}"},
        {"status": "error", "finished_at": _now_iso(),
         "result": "The laptop stopped before this run finished."}, returning=True)
    return len(stale)


def claim(client):
    """The oldest pending request, now marked running; None when there is nothing to do or another
    poller claimed it first."""
    rows = client.select("run_requests", {"status": "eq.pending", "order": "requested_at.asc",
                                          "limit": "1", "select": "id"})
    if not rows:
        return None
    rid = rows[0]["id"]
    claimed = client.update("run_requests", {"id": f"eq.{rid}", "status": "eq.pending"},
                            {"status": "running", "started_at": _now_iso()}, returning=True)
    return rid if claimed else None


def _finish(client, rid, status, result):
    client.update("run_requests", {"id": f"eq.{rid}"},
                  {"status": status, "finished_at": _now_iso(), "result": result[:RESULT_MAX]})


def _release(client, rid, result):
    """Back to pending (another crawl holds the lock); the next poll tries again."""
    client.update("run_requests", {"id": f"eq.{rid}"},
                  {"status": "pending", "started_at": None, "result": result[:RESULT_MAX]})


def latest_run_id():
    run = WatchRun.objects.order_by("-id").first()
    return run.id if run else 0


class _Tee:
    """A writable stream that copies everything to each of ``streams``."""

    def __init__(self, *streams):
        self.streams = streams

    def write(self, text):
        for stream in self.streams:
            stream.write(text)
        return len(text)

    def flush(self):
        for stream in self.streams:
            stream.flush()

    def isatty(self):   # Django's OutputWrapper asks, to decide on colours: plain text
        return False


def run_cycle():
    """One full cycle, exactly what the scheduled task runs. Returns the one-line outcome of the
    crawl it performed (a run created by this call, never an older one)."""
    before = latest_run_id()
    out = StringIO()
    try:
        # Into the summary and, through the poller's stdout, into poll.log: the whole run stays readable (#371).
        tee = _Tee(out, sys.stdout)
        call_command("cycle", trigger=WatchRun.Trigger.MANUAL, stdout=tee, stderr=tee)
        failure = ""
    except CommandError as exc:   # some step failed; the others still ran, so report both
        failure = f"{exc}. "
    run = WatchRun.objects.filter(id__gt=before).order_by("-id").first()
    detail = summarize(run) if run else "The crawl was skipped (another crawl was running)."
    if failure:
        raise CommandError(f"{failure}{detail}")
    return detail


COVERED = "Covered by a scheduled run."


def close_covered(client, started_at, detail):
    """Close the requests a cycle that crawled and pushed has just fulfilled (Issue #362): pending ones asked
    for before it started (its pull already had their filter edits). So a request waits at most until the next
    scheduled run, even when the poll task is down. Returns how many were closed."""
    done = client.update(
        "run_requests", {"status": "eq.pending", "requested_at": f"lt.{started_at.isoformat()}"},
        {"status": "done", "finished_at": _now_iso(), "result": f"{COVERED} | {detail}"[:RESULT_MAX]},
        returning=True)
    return len(done)


def process(client, runner=run_cycle, now=None):
    """One poll. Returns a short description of what happened (for the command's output)."""
    heartbeat(client)
    recovered = recover_stale(client, now)
    rid = claim(client)
    if rid is None:
        return f"no pending run request{f' (closed {recovered} stale)' if recovered else ''}"
    if crawl_lock.is_held():
        _release(client, rid, "Another crawl is running on the laptop; this request will start when it ends.")
        return f"request {rid} put back to pending: another crawl holds the lock"
    try:
        result = runner()
    except SystemExit as exc:
        _finish(client, rid, "error", f"The run ended unexpectedly (exit {exc.code}).")
        return f"request {rid} failed: exit {exc.code}"
    except Exception as exc:  # a failed cycle is an outcome to report, not a crash of the poller
        _finish(client, rid, "error", str(exc) if isinstance(exc, CommandError) else f"{type(exc).__name__}: {exc}")
        return f"request {rid} failed: {exc}"
    _finish(client, rid, "done", result)
    return f"request {rid} done"
