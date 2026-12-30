"""Copy the local database now (Issue #372); ``cycle`` does it at most once an hour on its own.

    python manage.py backup_db            # one compressed copy into backups/, then rotate
    python manage.py backup_db --list     # the copies kept, newest first
"""
from django.core.management.base import BaseCommand

from watcher.services import backup


class Command(BaseCommand):
    help = "Copy the local database into backups/ (consistent, compressed, rotated). --list shows the copies."

    def add_arguments(self, parser):
        parser.add_argument("--list", action="store_true", help="List the copies kept; make none.")

    def handle(self, *args, **opts):
        if not opts["list"]:
            made = backup.take()
            backup.mark_taken(made)
            self.stdout.write(f"backed up to {made.path} ({backup.human_size(made.size)})")
        copies = backup.backups()
        if not copies:
            self.stdout.write(f"no backups in {backup.backup_dir()}")
        for b in copies:
            self.stdout.write(f"{b.taken_at:%Y-%m-%d %H:%M}  {backup.human_size(b.size):>9}  {b.path.name}")
