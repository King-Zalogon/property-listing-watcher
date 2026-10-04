"""One full laptop cycle -- the Task Scheduler target (scheduled_run.bat).

    python manage.py cycle                     # everything
    python manage.py cycle --no-crawl          # just sync + site requests
    python manage.py cycle --no-cloud          # just the crawl (= run_watch)

Steps, each isolated so one failure doesn't stop the rest:
  1. pull   web triage (seen / dismissed / notes) from the cloud copy
  2. sites  process "add a site" requests from the web viewer (live dry-runs)
  3. crawl  run_watch over every enabled site (records a WatchRun)
  4. push   results to the cloud copy the web viewer reads
Cloud steps are skipped (not failed) when PW_SUPABASE_* aren't configured.
Exits non-zero if any step failed, so Task Scheduler shows the run as failed.
"""
import time

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from watcher.cloud.client import CloudClient, is_configured
from watcher.cloud.site_requests import MAX_PER_CYCLE, MAX_REQUEST_LIMIT, process_site_requests
from watcher.cloud.sync import SyncReport, pull, push
from watcher.models import WatchRun
from watcher.services import crawl_lock, preflight


class Command(BaseCommand):
    help = "Pull web triage, process site requests, crawl, push results (one scheduled cycle)."

    def add_arguments(self, parser):
        parser.add_argument("--no-crawl", action="store_true", help="Skip run_watch.")
        parser.add_argument("--no-cloud", action="store_true", help="Skip every cloud step.")
        parser.add_argument("--no-requests", action="store_true", help="Skip site requests.")
        parser.add_argument(
            "--request-limit",
            type=int,
            default=MAX_PER_CYCLE,
            help=(f"Maximum pending site requests to check this cycle (1-{MAX_REQUEST_LIMIT}; "
                  f"default: {MAX_PER_CYCLE})."),
        )
        parser.add_argument("--trigger", choices=WatchRun.Trigger.values, default=WatchRun.Trigger.CLI)

    def handle(self, *args, **opts):
        request_limit = opts["request_limit"]
        if not 1 <= request_limit <= MAX_REQUEST_LIMIT:
            raise CommandError(f"--request-limit must be between 1 and {MAX_REQUEST_LIMIT}.")
        preflight.require_migrated()
        cloud = not opts["no_cloud"] and is_configured()
        if not opts["no_cloud"] and not cloud:
            self.stdout.write(self.style.WARNING(
                "Cloud not configured (PW_SUPABASE_URL / PW_SUPABASE_SERVICE_KEY): crawl only."))
        failures = []
        client = CloudClient() if cloud else None
        try:
            if cloud:
                self._step("pull", failures, lambda: pull(client, SyncReport()).line())
            self._crawl_steps(opts, cloud, client, failures)
            if cloud:
                self._step("push", failures, lambda: push(client).line())
        finally:
            if client:
                client.close()
        if failures:
            raise CommandError(f"cycle finished with failed step(s): {', '.join(failures)}")
        self.stdout.write(self.style.SUCCESS("cycle complete."))

    def _crawl_steps(self, opts, cloud, client, failures):
        """Site requests + crawl make live requests, so they run under the
        cross-process crawl lock (Issue #58). If a manual crawl is still running
        after the wait, skip them (the next scheduled cycle catches up); pull
        and push touch only the cloud copy and always run."""
        wants_requests = cloud and not opts["no_requests"]
        if opts["no_crawl"] and not wants_requests:
            return
        try:
            scheduled = opts["trigger"] == WatchRun.Trigger.SCHEDULED
            with crawl_lock.hold("cycle", wait=crawl_lock.SCHEDULED_WAIT_SECONDS if scheduled else 0):
                if wants_requests:
                    report = self._step("sites", failures, lambda: process_site_requests(
                        client, limit=opts["request_limit"]))
                    if report and report.processed and not opts["no_crawl"]:
                        # Keep the >=5s politeness gap between the requests' last
                        # fetch and the crawl's first (they use separate fetchers).
                        time.sleep(settings.WATCHER["REQUEST_DELAY_SECONDS"])
                if not opts["no_crawl"]:
                    self._step("crawl", failures, lambda: call_command(
                        "run_watch", "--trigger", opts["trigger"],
                        stdout=self.stdout, stderr=self.stderr))
        except crawl_lock.CrawlBusy as exc:
            self.stdout.write(self.style.WARNING(f"{exc} Skipping site requests and crawl this cycle."))

    def _step(self, name, failures, fn):
        self.stdout.write(f"== {name}")
        try:
            result = fn()
        except Exception as exc:  # isolate steps
            failures.append(name)
            self.stdout.write(self.style.ERROR(f"   {name} failed: {type(exc).__name__}: {exc}"))
            return None
        if result is not None:
            self.stdout.write(f"   {result.line() if hasattr(result, 'line') else result}")
        return result
