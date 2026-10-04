"""Send a positive 'still alive' digest (config-gated; schedule e.g. weekly).

The heartbeat's *absence* is the dead-air signal: if the machine is off or Task
Scheduler never fires, nothing runs and nothing can self-alert.
"""
from django.conf import settings
from django.core.management.base import BaseCommand

from watcher.services.health_alerts import send_heartbeat


class Command(BaseCommand):
    help = "Send a positive proof-of-life heartbeat digest."

    def add_arguments(self, parser):
        parser.add_argument(
            "--force", action="store_true",
            help="Send even if PW_HEARTBEAT is not enabled.",
        )

    def handle(self, *args, **options):
        if not settings.WATCHER["HEARTBEAT_ENABLED"] and not options["force"]:
            self.stdout.write("Heartbeat disabled (set PW_HEARTBEAT=1 or use --force).")
            return
        item = send_heartbeat()
        self.stdout.write(self.style.SUCCESS(f"Heartbeat sent: {item.detail}"))
