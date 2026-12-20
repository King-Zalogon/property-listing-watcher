"""Daily copies of the local database (Issue #372).

The laptop's SQLite file holds what the cloud does not: every observation, the listing event log, property identity
and the owner's decisions. ``cycle`` makes one copy a day (``BACKUP_EVERY_DAYS``) before it writes anything, with
SQLite's online backup API (consistent while the file is open), gzip-compressed into ``BACKUP_DIR`` (git-ignored).
Rotation keeps the ``KEEP_DAILY`` newest copies plus the newest copy of each of the last ``KEEP_WEEKLY`` ISO weeks.
"""
import gzip
import shutil
import sqlite3
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.utils import timezone

KEEP_DAILY = 7
KEEP_WEEKLY = 4
KEY = "backup_at"
PREFIX, SUFFIX = "db-", ".sqlite3.gz"
STAMP = "%Y%m%d-%H%M%S"
BATCH_PAGES = 4096          # copy in batches, so a writer elsewhere is never blocked for the whole copy
TIMEOUT_SECONDS = 300       # Python retries a busy source without end: give up after this instead


@dataclass(frozen=True)
class Backup:
    path: Path
    taken_at: datetime
    size: int


def backup_dir():
    configured = settings.WATCHER.get("BACKUP_DIR") or ""
    return Path(configured) if configured else Path(settings.BASE_DIR) / "backups"


def backups(folder=None):
    """The copies in ``folder``, newest first; files that are not ours are ignored."""
    out = []
    for path in (folder or backup_dir()).glob(f"{PREFIX}*{SUFFIX}"):
        try:
            taken = datetime.strptime(path.name[len(PREFIX):-len(SUFFIX)], STAMP)
        except ValueError:
            continue
        out.append(Backup(path, taken, path.stat().st_size))
    return sorted(out, key=lambda b: b.taken_at, reverse=True)


def _deadline(seconds):
    """A backup progress callback that aborts the copy after ``seconds`` (a writer holding the lock that long)."""
    end = time.monotonic() + seconds

    def progress(status, remaining, total):
        if time.monotonic() > end:
            raise TimeoutError(f"database backup gave up after {seconds}s ({remaining} of {total} pages left)")
    return progress


def take(folder=None, now=None):
    """Copy the open database into a new compressed file and rotate. Returns the new Backup."""
    folder = folder or backup_dir()
    folder.mkdir(parents=True, exist_ok=True)
    now = timezone.localtime(now or timezone.now()).replace(tzinfo=None)
    target = folder / f"{PREFIX}{now.strftime(STAMP)}{SUFFIX}"
    if connection.in_atomic_block:
        # SQLite sees its own open write transaction as a lock and Python's backup retries forever.
        raise RuntimeError("a database backup must run outside a transaction")
    connection.ensure_connection()
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        raw = Path(tmp) / "copy.sqlite3"
        dst = sqlite3.connect(raw)
        try:
            connection.connection.backup(dst, pages=BATCH_PAGES, progress=_deadline(TIMEOUT_SECONDS))
        finally:
            dst.close()
        partial = target.with_name(target.name + ".part")
        with raw.open("rb") as src, gzip.open(partial, "wb", compresslevel=6) as out:
            shutil.copyfileobj(src, out, 1 << 20)
        partial.replace(target)                 # a half-written copy never looks like a backup
    rotate(folder)
    return next(b for b in backups(folder) if b.path == target)


def rotate(folder=None):
    """Delete the copies neither the daily nor the weekly window keeps. Returns the deleted paths."""
    copies = backups(folder)
    keep = {b.path for b in copies[:KEEP_DAILY]}
    weeks = []
    for b in copies:                            # newest first: the first copy seen of a week is its newest
        week = b.taken_at.isocalendar()[:2]
        if week not in weeks:
            weeks.append(week)
            if len(weeks) <= KEEP_WEEKLY:
                keep.add(b.path)
    gone = [b.path for b in copies if b.path not in keep]
    for path in gone:
        path.unlink(missing_ok=True)
    return gone


def restore(backup_path, target):
    """Write the copy at ``backup_path`` over the database file ``target``, after saving the current file next to it
    (``<name>.before-restore-<stamp>``). Returns that safety copy's path, or None when there was no file."""
    backup_path, target = Path(backup_path), Path(target)
    with gzip.open(backup_path, "rb") as src:
        head = src.read(16)
    if head != b"SQLite format 3\x00":
        raise ValueError(f"{backup_path.name} is not a compressed SQLite database")
    safety = None
    if target.exists():
        safety = target.with_name(f"{target.name}.before-restore-{datetime.now().strftime(STAMP)}")
        shutil.copy2(target, safety)
    partial = target.with_name(target.name + ".restoring")
    with gzip.open(backup_path, "rb") as src, partial.open("wb") as out:
        shutil.copyfileobj(src, out, 1 << 20)
    for leftover in (target.with_name(target.name + "-wal"), target.with_name(target.name + "-shm")):
        leftover.unlink(missing_ok=True)        # stale write-ahead pages of the old file must not replay onto the copy
    partial.replace(target)
    return safety


def due(now=None):
    """True when no copy was made for ``BACKUP_EVERY_DAYS`` (0 disables the cycle step)."""
    from ..models import SyncState

    every = settings.WATCHER.get("BACKUP_EVERY_DAYS", 1)
    if every <= 0:
        return False
    row = SyncState.objects.filter(key=KEY).first()
    # A few minutes of slack: a daily schedule must not skip a day because today's run started a bit earlier.
    return row is None or row.updated_at < (now or timezone.now()) - timedelta(days=every) + timedelta(minutes=30)


def mark_taken(backup):
    from ..models import SyncState

    SyncState.objects.update_or_create(key=KEY, defaults={"value": backup.path.name})


def human_size(size):
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size} B"
