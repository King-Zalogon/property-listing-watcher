"""Cross-process crawl lock (Issue #58).

The politeness guardrail is ">=5s between requests across all sites, one shared
Fetcher per run". A Fetcher only throttles itself, so two crawls running at once
(scheduled `cycle`, in-app Run now / Check for new agencies / Approve, a second
dev server) would together break the rule. Every command that crawls therefore
holds this lock for the duration of its crawl.

Implementation: an exclusive lock *file* created atomically with
`os.open(O_CREAT | O_EXCL)` holding `{pid, started, label}` as JSON. Only the
standard library and POSIX/Windows-neutral calls are used (no `fcntl`/`msvcrt`):
on Windows, PID liveness comes from `OpenProcess`/`GetExitCodeProcess` via
ctypes, because `os.kill(pid, 0)` there would terminate the process.

A lock is *stale* when its PID is dead, or when its heartbeat has been silent for
HEARTBEAT_STALE_SECONDS (PID reuse / a wedged process); it is then taken over and a
warning is logged. The heartbeat is the lock file's mtime, touched by `heartbeat()`
from the shared Fetcher on every request, so a live crawl that is still making
requests is never taken over however long it runs (Issue #61).
The takeover (unlink + re-create) has a tiny race if two processes recover the
same stale lock at the same instant; the window is microseconds and needs a
crashed holder, so it is accepted.

The lock is re-entrant for the same thread, so `cycle` can hold it across its
"site requests" and "crawl" steps while `run_watch` (called inside) takes it again.
"""
import contextlib
import json
import logging
import os
import threading
import time
from pathlib import Path

from django.conf import settings

log = logging.getLogger(__name__)

# A live holder refreshes the lock (via Fetcher requests) at least every
# HEARTBEAT_INTERVAL_SECONDS; no refresh for HEARTBEAT_STALE_SECONDS means it is wedged.
# A single request attempt is bounded by the fetch timeout (~30s), so 10 minutes of
# silence is far beyond any healthy gap.
HEARTBEAT_INTERVAL_SECONDS = 30
HEARTBEAT_STALE_SECONDS = 10 * 60
# Scheduled runs wait this long for an in-flight manual crawl before skipping.
SCHEDULED_WAIT_SECONDS = 15 * 60
POLL_SECONDS = 5
# sysexits EX_TEMPFAIL: "busy, try again"; in-app wrappers map it to a message.
EXIT_BUSY = 75
BUSY_MESSAGE = "A crawl is already in progress"

_local = threading.local()


class CrawlBusy(Exception):
    """Another crawl holds the lock."""

    def __init__(self, info=None):
        self.info = info or {}
        who = self.info.get("label") or "another crawl"
        pid = self.info.get("pid")
        super().__init__(f"{BUSY_MESSAGE} ({who}{f', pid {pid}' if pid else ''}).")


def lock_path():
    override = os.environ.get("PW_CRAWL_LOCK")
    if override:
        return Path(override)
    db = os.environ.get("PW_DB_PATH")
    base = Path(db).parent if db else Path(settings.BASE_DIR)
    return base / "crawl.lock"


def _pid_alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            # 5 = ACCESS_DENIED: the process exists but isn't ours to query.
            return ctypes.get_last_error() == 5
        try:
            code = wintypes.DWORD()
            ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return bool(ok) and code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _is_stale(info):
    if not isinstance(info, dict):
        # Unreadable/half-written: give a fresh writer a moment, then treat as stale
        # only by age (handled by the caller via mtime).
        return None
    return not _pid_alive(info.get("pid"))


def _silent_for(path):
    """Seconds since the lock file was last written or heart-beaten (inf if gone)."""
    try:
        return time.time() - path.stat().st_mtime
    except OSError:
        return float("inf")


def _stale(path, info):
    verdict = _is_stale(info)
    if verdict is None:  # no parseable content: fall back to the file's age
        return _silent_for(path) > 30
    return verdict or _silent_for(path) > HEARTBEAT_STALE_SECONDS


def _try_create(path, label):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"pid": os.getpid(), "started": time.time(), "label": label}, f)


def _acquire_once(path, label):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        _try_create(path, label)
        return
    except FileExistsError:
        pass
    info = _read(path)
    if not _stale(path, info):
        raise CrawlBusy(info)
    if isinstance(info, dict) and _pid_alive(info.get("pid")):
        log.warning(
            "Taking over crawl lock %s from a LIVE process (holder %s): no heartbeat for %.0fs. "
            "Two crawls may overlap if it is still fetching.", path, info, _silent_for(path))
    else:
        log.warning("Taking over stale crawl lock %s (holder %s)", path, info)
    with contextlib.suppress(FileNotFoundError):
        path.unlink()
    try:
        _try_create(path, label)
    except FileExistsError:  # someone else recovered it first
        raise CrawlBusy(_read(path)) from None


def heartbeat(force=False):
    """Refresh the lock this thread holds (no-op otherwise). Throttled to one touch
    per HEARTBEAT_INTERVAL_SECONDS; never refreshes a lock owned by another PID."""
    if getattr(_local, "depth", 0) <= 0:
        return
    now = time.monotonic()
    if not force and now - getattr(_local, "last_beat", 0.0) < HEARTBEAT_INTERVAL_SECONDS:
        return
    _local.last_beat = now
    path = lock_path()
    info = _read(path)
    if isinstance(info, dict) and info.get("pid") == os.getpid():
        with contextlib.suppress(OSError):
            os.utime(path)


def current_holder():
    """The live holder's info dict, or None when no crawl holds the lock."""
    path = lock_path()
    if not path.exists():
        return None
    info = _read(path)
    return None if _stale(path, info) else (info or {})


def is_held():
    return current_holder() is not None


@contextlib.contextmanager
def hold(label, wait=0, poll=POLL_SECONDS):
    """Hold the crawl lock for the block. Raises CrawlBusy if it can't be taken
    within `wait` seconds (0 = fail fast). Re-entrant within one thread."""
    if getattr(_local, "depth", 0) > 0:
        _local.depth += 1
        try:
            yield
        finally:
            _local.depth -= 1
        return
    path = lock_path()
    deadline = time.monotonic() + wait
    while True:
        try:
            _acquire_once(path, label)
            break
        except CrawlBusy:
            if time.monotonic() >= deadline:
                raise
            time.sleep(min(poll, max(0.0, deadline - time.monotonic())))
    _local.depth = 1
    heartbeat(force=True)
    try:
        yield
    finally:
        _local.depth = 0
        info = _read(path)
        # Only remove our own lock (it may have been taken over if our heartbeat went silent).
        if isinstance(info, dict) and info.get("pid") == os.getpid():
            with contextlib.suppress(OSError):
                path.unlink()


def busy_exit(command, exc):
    """Report a busy lock on the command's stderr and exit EXIT_BUSY."""
    command.stderr.write(f"CRAWL_BUSY {exc}")
    raise SystemExit(EXIT_BUSY)
