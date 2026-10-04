"""Pick up "Run now" requests left by the web viewer (Issue #125).

    python manage.py poll_run_requests                    # check once (Task Scheduler, every 5 min)
    python manage.py poll_run_requests --loop --every 60  # stay resident and check every minute

Each check tells the web the laptop is alive; if a request is pending it runs one full cycle
(pull web edits and filters, check requested sites, crawl, push) and reports the outcome back.
Nothing is crawled when there is no request, so a frequent schedule costs one small HTTPS call.
"""
import time

import httpx
from django.core.management.base import BaseCommand, CommandError

from watcher.cloud.client import CloudClient, CloudError, is_configured
from watcher.cloud.run_requests import process
from watcher.services import preflight


class Command(BaseCommand):
    help = "Check the cloud for a web 'Run now' request and run a cycle when there is one."

    def add_arguments(self, parser):
        parser.add_argument("--loop", action="store_true", help="Keep checking instead of once.")
        parser.add_argument("--every", type=int, default=60, help="Seconds between checks with --loop (min 15).")

    def handle(self, *args, **opts):
        preflight.require_migrated()
        if not is_configured():
            raise CommandError("Cloud not configured: set PW_SUPABASE_URL and PW_SUPABASE_SERVICE_KEY in .env.")
        every = max(15, opts["every"])
        try:
            while True:
                self._check_once()
                if not opts["loop"]:
                    return
                time.sleep(every)
        except KeyboardInterrupt:
            self.stdout.write("Stopped.")

    def _check_once(self):
        try:
            with CloudClient() as client:
                self.stdout.write(f"{time.strftime('%H:%M:%S')} {process(client)}")
        except (CloudError, httpx.HTTPError) as exc:   # offline or Supabase unreachable: try again next time
            self.stderr.write(f"{time.strftime('%H:%M:%S')} cloud unreachable: {exc}")
