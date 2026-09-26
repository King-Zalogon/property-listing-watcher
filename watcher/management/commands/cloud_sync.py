"""Sync with the cloud copy the web viewer reads (Supabase).

    python manage.py cloud_sync            # pull web triage, then push everything
    python manage.py cloud_sync --push     # push only
    python manage.py cloud_sync --pull     # pull triage only

Needs PW_SUPABASE_URL + PW_SUPABASE_SERVICE_KEY in .env (see docs/CLOUD.md).
"""
from django.core.management.base import BaseCommand, CommandError

from watcher.cloud.client import CloudClient, CloudError
from watcher.cloud.sync import SyncReport, pull_triage, push, sync


class Command(BaseCommand):
    help = "Push results to / pull web triage from the cloud copy (Supabase)."

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group()
        group.add_argument("--push", action="store_true", help="Push only.")
        group.add_argument("--pull", action="store_true", help="Pull web triage only.")

    def handle(self, *args, **opts):
        try:
            with CloudClient() as client:
                if opts["push"]:
                    report = push(client)
                elif opts["pull"]:
                    report = pull_triage(client, SyncReport())
                else:
                    report = sync(client)
        except CloudError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(f"cloud sync: {report.line()}"))
