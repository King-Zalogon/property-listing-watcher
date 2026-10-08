"""Execute one durable request created by the local Sites page."""
from django.core.management.base import BaseCommand

from watcher.services.manual_run import run_request


class Command(BaseCommand):
    help = "Claim and execute a persisted local manual crawl request."

    def add_arguments(self, parser):
        parser.add_argument("request_id", type=int)

    def handle(self, *args, **options):
        run_request(options["request_id"])
