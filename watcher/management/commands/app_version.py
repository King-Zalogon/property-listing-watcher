"""Print the app version: ``python manage.py app_version`` (Issue #180)."""
import json

from django.core.management.base import BaseCommand

from watcher.version import get_version, label


class Command(BaseCommand):
    help = "Print the version of this copy of the app (VERSION file + git commit)."

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true", help="Machine-readable output.")

    def handle(self, *args, **options):
        info = get_version()
        self.stdout.write(json.dumps(info) if options["json"] else f"Property Watcher {label(info)}")
