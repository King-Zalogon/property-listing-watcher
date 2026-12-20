"""Put a backup back as the local database (Issue #372).

    python manage.py backup_db --list                        # pick one
    python manage.py restore_db db-20261220-080000.sqlite3.gz --yes

It refuses while a crawl holds the crawl lock (a run would write over the restored file), and it keeps the current
database next to it as ``db.sqlite3.before-restore-<time>`` first, so a restore can itself be undone.
"""
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from watcher.services import backup, crawl_lock


class Command(BaseCommand):
    help = "Restore the local database from a backup made by backup_db / cycle (keeps the current one first)."

    def add_arguments(self, parser):
        parser.add_argument("backup", help="A file name from `backup_db --list`, or a path.")
        parser.add_argument("--yes", action="store_true", help="Really replace the database (required).")

    def handle(self, *args, **opts):
        path = Path(opts["backup"])
        if not path.exists():
            path = backup.backup_dir() / opts["backup"]
        if not path.exists():
            raise CommandError(f"no backup named {opts['backup']} (see `python manage.py backup_db --list`)")
        target = Path(settings.DATABASES["default"]["NAME"])
        if not opts["yes"]:
            raise CommandError(f"This replaces {target} with {path.name}. Repeat with --yes to do it.")
        if crawl_lock.is_held():
            raise CommandError("A crawl is running (crawl lock held): wait for it to end, then restore.")
        connection.close()
        try:
            safety = backup.restore(path, target)
        except (OSError, ValueError) as exc:
            raise CommandError(f"restore failed, nothing changed: {exc}") from exc
        kept = f"; the previous database is kept as {safety.name}" if safety else ""
        self.stdout.write(self.style.SUCCESS(f"restored {target.name} from {path.name}{kept}"))
