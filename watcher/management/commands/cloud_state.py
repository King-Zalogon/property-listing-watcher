"""Initialize the private Supabase checkpoint from the owner's existing DB."""
from django.core.management.base import BaseCommand, CommandError

from watcher.cloud.client import CloudClient, CloudError
from watcher.cloud.state import StateLease, seed
from watcher.services import preflight


class Command(BaseCommand):
    help = "Seed the private shared crawler-state checkpoint from this laptop's SQLite database."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=("seed",), help="Initialize the checkpoint from this laptop.")

    def handle(self, *args, **opts):
        preflight.require_migrated()
        try:
            with CloudClient() as client:
                with StateLease(client) as lease:
                    result = seed(client, lease)
        except CloudError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(
            f"Private crawler-state checkpoint seeded ({result['compressed_bytes']} compressed bytes)."
        ))
