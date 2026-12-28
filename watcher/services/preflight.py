"""Checks a long-running command makes before touching the database or the network."""
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor


def pending():
    """Names of the migrations the code has and this database does not."""
    executor = MigrationExecutor(connection)
    return [f"{m.app_label}.{m.name}" for m, _ in executor.migration_plan(executor.loader.graph.leaf_nodes())]


def migrate_unattended():
    """Apply pending migrations at the start of a scheduled run (Issue #427), so a `git pull` never stops the crawls
    until someone notices. No backup, no migration. Returns a line for the log, or None when there was nothing to do.
    The caller holds the crawl lock: nothing else of ours is writing."""
    from . import backup

    names = pending()
    if not names or not settings.WATCHER.get("AUTO_MIGRATE", True):
        return None
    try:
        copy = backup.take()
    except Exception as exc:
        raise CommandError(
            f"{len(names)} database migration(s) are pending and were not applied, because the backup that must come "
            f"first failed ({type(exc).__name__}: {exc}). Free some disk space, or run `python manage.py migrate` "
            "yourself.") from exc
    try:
        call_command("migrate", interactive=False, verbosity=0)
    except Exception as exc:
        raise CommandError(
            f"applying {', '.join(names)} failed ({type(exc).__name__}: {exc}); nothing was crawled. To go back to the "
            f"database as it was: `python manage.py restore_db {copy.path.name} --yes`.") from exc
    return f"applied {len(names)} migration(s): {', '.join(names)} (backup first: {copy.path.name})"


def require_migrated():
    """Fail with a clear instruction instead of a raw "no such column" traceback halfway through a
    crawl when a pull brought new migrations that were not applied yet."""
    names = pending()
    if names:
        first = ", ".join(names[:3])
        more = f" and {len(names) - 3} more" if len(names) > 3 else ""
        raise CommandError(
            f"{len(names)} database migration(s) are not applied yet ({first}{more}). "
            "Run `python manage.py migrate` first, then repeat this command.")
