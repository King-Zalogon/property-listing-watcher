"""Distances from each located listing to the nearest subte, train, metrobús and park (Issue #236). Offline."""
from django.core.management.base import BaseCommand

from watcher.geo.places import update_all
from watcher.services import preflight


class Command(BaseCommand):
    help = ("Store the nearest subte/train/metrobús/park of every located listing whose point changed. "
            "Uses the open data in watcher/geo/data (no network); safe to repeat.")

    def handle(self, *args, **opts):
        preflight.require_migrated()
        self.stdout.write(self.style.SUCCESS(f"{update_all()} listing(s) updated."))
