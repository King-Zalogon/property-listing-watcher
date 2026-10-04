"""Approve one needs-review roster candidate in a time-boxed subprocess (Issue #50).

The in-app Approve button runs this (via manual_sync.approve_now) instead of
crawling inside the HTTP request thread, so a slow catalog or dead host can't
hold the browser indefinitely and can't crawl alongside a sync.

    python manage.py approve_candidate 42 --budget 240

The last stdout line is machine-readable: `RESULT ok=<0|1> <message>`.
Same single throttled Fetcher and robots.txt checks as every other triage.
"""
from django.core.management.base import BaseCommand, CommandError

from watcher.models import RosterCandidate
from watcher.services import crawl_lock, preflight
from watcher.services.roster_triage import APPROVE_BUDGET_SECONDS, approve_candidate


class Command(BaseCommand):
    help = "Re-check and onboard one needs-review roster candidate, time-boxed."

    def add_arguments(self, parser):
        parser.add_argument("candidate_id", type=int)
        parser.add_argument("--budget", type=int, default=APPROVE_BUDGET_SECONDS,
                            help="Stop the re-check after this many seconds (default %(default)s).")

    def handle(self, *args, **opts):
        preflight.require_migrated()
        try:
            cand = RosterCandidate.objects.get(pk=opts["candidate_id"])
        except RosterCandidate.DoesNotExist:
            raise CommandError(f"No candidate with id {opts['candidate_id']}") from None
        try:
            with crawl_lock.hold("approve_candidate"):  # Issue #58: one crawl at a time
                ok, msg = approve_candidate(cand, budget_seconds=opts["budget"] or None)
        except crawl_lock.CrawlBusy as exc:
            ok, msg = False, f"{exc} Try again in a moment."
        self.stdout.write(f"RESULT ok={int(ok)} {' '.join(msg.split())}")
