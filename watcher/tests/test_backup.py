"""Daily copies of the local database (Issue #372): consistent, compressed, rotated, and restorable."""
import gzip
import sqlite3
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from watcher.models import Site, SyncState
from watcher.services import backup, crawl_lock


def _rows(db_file, sql):
    with sqlite3.connect(db_file) as conn:
        return conn.execute(sql).fetchall()


def _touch(folder, when, size=10):
    path = folder / f"{backup.PREFIX}{when.strftime(backup.STAMP)}{backup.SUFFIX}"
    path.write_bytes(b"x" * size)
    return path


@pytest.mark.django_db(transaction=True)
def test_a_backup_is_a_compressed_consistent_copy_that_restores(tmp_path):
    Site.objects.create(name="Hakim", base_url="https://hakim.example")
    made = backup.take(folder=tmp_path)
    assert made.path.name.startswith("db-") and made.path.name.endswith(".sqlite3.gz") and made.size > 0
    Site.objects.create(name="Added after the backup", base_url="https://later.example")
    target = tmp_path / "restored.sqlite3"
    assert backup.restore(made.path, target) is None                  # nothing there before: no safety copy
    assert _rows(target, "select name from watcher_site") == [("Hakim",)]
    # Restoring over an existing file keeps that file first.
    safety = backup.restore(made.path, target)
    assert safety.name.startswith("restored.sqlite3.before-restore-") and safety.exists()


def test_only_a_compressed_sqlite_file_is_restored(tmp_path):
    bogus = tmp_path / "db-20261220-080000.sqlite3.gz"
    with gzip.open(bogus, "wb") as f:
        f.write(b"not a database")
    target = tmp_path / "db.sqlite3"
    target.write_bytes(b"current")
    with pytest.raises(ValueError, match="not a compressed SQLite database"):
        backup.restore(bogus, target)
    assert target.read_bytes() == b"current"                         # untouched


def test_rotation_keeps_seven_daily_and_the_newest_of_four_weeks(tmp_path):
    start = datetime(2026, 12, 20, 8, 0)                             # a Sunday
    paths = [_touch(tmp_path, start - timedelta(days=d)) for d in range(40)]
    (tmp_path / "notes.txt").write_text("not ours")
    gone = backup.rotate(tmp_path)
    kept = {b.taken_at for b in backup.backups(tmp_path)}
    daily = {start - timedelta(days=d) for d in range(7)}
    assert daily <= kept
    # The newest copy of each of the 4 newest ISO weeks; the current week's newest is today's.
    weeks = {(start - timedelta(days=d)).isocalendar()[:2] for d in range(40)}
    newest_weeks = sorted(weeks, reverse=True)[:4]
    assert {k.isocalendar()[:2] for k in kept} == set(newest_weeks)
    assert len(kept) == 7 + 3 and len(gone) == 40 - 10
    assert (tmp_path / "notes.txt").exists() and all(p.exists() == (p not in gone) for p in paths)


@pytest.mark.django_db(transaction=True)
def test_the_backup_is_due_daily_and_can_be_turned_off(settings, tmp_path):
    settings.WATCHER = {**settings.WATCHER, "BACKUP_EVERY_DAYS": 1}
    assert backup.due()
    backup.mark_taken(backup.take(folder=tmp_path))
    assert not backup.due()
    assert backup.due(now=timezone.now() + timedelta(hours=23, minutes=45))   # a slightly early run still copies
    settings.WATCHER = {**settings.WATCHER, "BACKUP_EVERY_DAYS": 0}
    assert not backup.due()


@pytest.mark.django_db(transaction=True)
def test_cycle_backs_up_before_anything_writes_once_a_day(settings, tmp_path, monkeypatch):
    settings.WATCHER = {**settings.WATCHER, "BACKUP_EVERY_DAYS": 1, "BACKUP_DIR": str(tmp_path / "b")}
    monkeypatch.setattr("watcher.management.commands.cycle.call_command", lambda *a, **k: None)
    out = StringIO()
    call_command("cycle", "--no-cloud", stdout=out)
    text = out.getvalue()
    assert "== backup" in text and "1 kept" in text
    assert text.index("== backup") < text.index("== places")
    call_command("cycle", "--no-cloud", stdout=StringIO())
    call_command("cycle", "--no-cloud", "--no-crawl", stdout=StringIO())
    assert len(backup.backups(Path(settings.WATCHER["BACKUP_DIR"]))) == 1
    assert SyncState.objects.get(key=backup.KEY).value.endswith(".sqlite3.gz")


@pytest.mark.django_db(transaction=True)
def test_the_commands_list_and_refuse_without_yes_or_during_a_crawl(settings, tmp_path):
    settings.WATCHER = {**settings.WATCHER, "BACKUP_DIR": str(tmp_path)}
    out = StringIO()
    call_command("backup_db", stdout=out)
    name = backup.backups(tmp_path)[0].path.name
    assert "backed up to" in out.getvalue() and name in out.getvalue()
    listing = StringIO()
    call_command("backup_db", "--list", stdout=listing)
    assert name in listing.getvalue() and len(backup.backups(tmp_path)) == 1    # --list makes none
    with pytest.raises(CommandError, match="Repeat with --yes"):
        call_command("restore_db", name)
    with pytest.raises(CommandError, match="no backup named"):
        call_command("restore_db", "db-19990101-000000.sqlite3.gz", "--yes")
    with crawl_lock.hold("test"):
        with pytest.raises(CommandError, match="crawl is running"):
            call_command("restore_db", name, "--yes")


@pytest.mark.django_db
def test_a_backup_inside_a_transaction_refuses_instead_of_hanging(tmp_path):
    """SQLite sees its own open write transaction as a lock; Python's backup would retry without end."""
    Site.objects.create(name="Hakim", base_url="https://hakim.example")      # pytest-django wraps this in a transaction
    with pytest.raises(RuntimeError, match="outside a transaction"):
        backup.take(folder=tmp_path)


def test_a_backup_that_waits_too_long_gives_up():
    progress = backup._deadline(0)
    with pytest.raises(TimeoutError, match="gave up after 0s"):
        progress(5, 10, 100)
