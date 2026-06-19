"""Bounded observation retention — keep history useful, keep the DB finite."""
from django.conf import settings
from django.core.management.base import BaseCommand

from watcher.services.retention import prune_observations


class Command(BaseCommand):
    help = "Prune old observations (keeps >= N per listing and anything within the window)."

    def add_arguments(self, parser):
        parser.add_argument("--keep", type=int, default=settings.WATCHER["RETAIN_OBSERVATIONS_MIN"])
        parser.add_argument("--days", type=int, default=settings.WATCHER["RETAIN_OBSERVATIONS_DAYS"])
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        n = prune_observations(
            keep=options["keep"], days=options["days"], dry_run=options["dry_run"]
        )
        verb = "would prune" if options["dry_run"] else "pruned"
        self.stdout.write(self.style.SUCCESS(
            f"{verb} {n} observation(s) (keep>={options['keep']}, window={options['days']}d)."
        ))
