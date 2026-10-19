"""Backfill the listing event log from the observations (Issue #244). Idempotent: run it as often as you like."""
from django.core.management.base import BaseCommand

from watcher.services import preflight
from watcher.services.lifecycle import rebuild_from_observations


class Command(BaseCommand):
    help = ("Append the lifecycle events the observations prove (first seen, price cuts/raises, m2/rooms changes) "
            "and the log lacks. Never edits or deletes an event; status history cannot be rebuilt.")

    def handle(self, *args, **opts):
        preflight.require_migrated()
        added = rebuild_from_observations()
        self.stdout.write(self.style.SUCCESS(f"{added} event(s) added."))
