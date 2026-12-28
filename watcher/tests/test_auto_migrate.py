"""Issue #427: the scheduled cycle applies pending migrations by itself, but never without a backup. One test runs the
real thing in a separate process, on a throwaway database file left one migration behind."""
import os
import sqlite3
import subprocess
import sys
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.core.management import CommandError, call_command

from watcher.management.commands import cycle as cycle_command
from watcher.services import backup, crawl_lock, preflight

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def world(db, monkeypatch):
    """Two pending migrations until `migrate` runs; `calls` is the order things happened in."""
    w = SimpleNamespace(names=["watcher.0098_a", "watcher.0099_b"], calls=[], backup_error=None, migrate_error=None)

    def take():
        assert crawl_lock.is_held()
        if w.backup_error:
            raise w.backup_error
        w.calls.append("backup")
        return SimpleNamespace(path=Path("db-20261228-080000.sqlite3.gz"))

    def migrate(name, **kw):
        assert name == "migrate" and crawl_lock.is_held()
        w.calls.append("migrate")
        if w.migrate_error:
            raise w.migrate_error
        w.names = []
    monkeypatch.setattr(preflight, "pending", lambda: list(w.names))
    monkeypatch.setattr(backup, "take", take)
    monkeypatch.setattr(preflight, "call_command", migrate)
    monkeypatch.setattr(cycle_command.Command, "_run_cycle", lambda self, opts: w.calls.append("cycle"))
    return w


def _cycle(trigger="scheduled"):
    out = StringIO()
    call_command("cycle", "--no-cloud", "--trigger", trigger, stdout=out)
    return out.getvalue()


def test_a_scheduled_run_backs_up_migrates_and_goes_on(world):
    text = _cycle()
    assert world.calls == ["backup", "migrate", "cycle"]
    assert "applied 2 migration(s): watcher.0098_a, watcher.0099_b (backup first: db-20261228-080000.sqlite3.gz)" in text
    assert not crawl_lock.is_held()


def test_nothing_pending_makes_no_extra_backup(world):
    world.names = []
    assert "migrate" not in _cycle() and world.calls == ["cycle"]


@pytest.mark.parametrize("trigger", ["manual", "cli"])
def test_a_run_somebody_started_still_asks(world, trigger):
    with pytest.raises(CommandError, match="python manage.py migrate"):
        _cycle(trigger)
    assert world.calls == []


def test_it_can_be_turned_off(world, settings):
    settings.WATCHER = {**settings.WATCHER, "AUTO_MIGRATE": False}
    with pytest.raises(CommandError, match="Run `python manage.py migrate` first"):
        _cycle()
    assert world.calls == []


def test_no_backup_no_migration(world):
    world.backup_error = OSError("No space left on device")
    with pytest.raises(CommandError, match=r"were not applied.*No space left on device"):
        _cycle()
    assert world.calls == []


def test_a_failed_migration_stops_the_run_and_names_the_backup(world):
    world.migrate_error = RuntimeError("duplicate column")
    with pytest.raises(CommandError, match=r"duplicate column.*restore_db db-20261228-080000\.sqlite3\.gz --yes"):
        _cycle()
    assert world.calls == ["backup", "migrate"]


def test_it_never_migrates_under_a_running_crawl(world, monkeypatch):
    def busy(*a, **k):
        raise crawl_lock.CrawlBusy({"label": "run_watch"})
    monkeypatch.setattr(crawl_lock, "hold", busy)
    with pytest.raises(CommandError, match="the next scheduled run applies them"):
        _cycle()
    assert world.calls == []


def test_the_real_thing_on_a_database_that_is_one_migration_behind(tmp_path):
    db, copies = tmp_path / "db.sqlite3", tmp_path / "copies"
    env = {**os.environ, "PW_DB_PATH": str(db), "PW_BACKUP_DIR": str(copies), "PW_SUPABASE_URL": "",
           "PW_LOG_JSON": "0", "PW_ROSTER_SWEEP_PER_CYCLE": "0"}

    def manage(*args):
        return subprocess.run([sys.executable, "manage.py", *args], cwd=REPO, env=env, capture_output=True, text=True,
                              timeout=120)
    names = sorted(p.stem for p in (REPO / "watcher" / "migrations").glob("0*.py"))
    assert manage("migrate", "-v0").returncode == 0
    back = manage("migrate", "watcher", names[-2], "-v0")
    assert back.returncode == 0, back.stderr
    run = manage("cycle", "--no-cloud", "--no-crawl", "--trigger", "scheduled")
    assert run.returncode == 0, run.stderr
    assert f"applied 1 migration(s): watcher.{names[-1]}" in run.stdout and "cycle complete" in run.stdout
    assert len(list(copies.glob("db-*.sqlite3.gz"))) == 1
    with sqlite3.connect(db) as conn:
        assert conn.execute("select count(*) from django_migrations where name = ?", (names[-1],)).fetchone() == (1,)
