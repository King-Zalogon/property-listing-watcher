"""Triage new public-roster candidates into RosterCandidate rows (Prompt #24).

Wraps the roster_triage service so the in-app "Check for new agencies" button
can call it as a subprocess (same pattern as manual_run/run_watch). Distinct
from `sync_agencies` (Prompt #15), which dry-runs to stdout only — this one
persists results the UI can display and act on.

    python manage.py sync_roster                 # triage new roster URLs (bounded by --limit)
    python manage.py sync_roster --limit 8       # cap candidates processed this run
    python manage.py sync_roster --url https://x --url https://y   # (re)triage a specific set
    python manage.py sync_roster --budget 180    # time-box the run (the in-app button does this)

Never loosens robots.txt / the >=5s throttle — a single shared fetcher spans the
whole run.
"""
from django.core.management.base import BaseCommand

from watcher.services import crawl_lock, preflight
from watcher.services.roster_triage import sync_roster


class Command(BaseCommand):
    help = "Triage new public-roster candidates, persisting RosterCandidate rows."

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit", type=int, default=12,
            help="Max new candidates to process this run (keeps a web-triggered run "
                 "within its timeout). Default 12; use 0 for no limit (CLI only).",
        )
        parser.add_argument(
            "--url", action="append",
            help="Triage a specific URL instead of the roster diff (repeatable).",
        )
        parser.add_argument(
            "--budget", type=int, default=0,
            help="Stop cleanly between candidates after this many seconds and cap each "
                 "candidate's triage time (Issue #47). Default 0: no limit.",
        )

    def handle(self, *args, **opts):
        preflight.require_migrated()
        limit = opts["limit"] or None  # 0 -> None (no cap)
        try:
            with crawl_lock.hold("sync_roster"):  # Issue #58: one crawl at a time
                sync_roster(limit=limit, urls=opts.get("url"), stdout=self.stdout,
                            budget_seconds=opts["budget"] or None)
        except crawl_lock.CrawlBusy as exc:
            crawl_lock.busy_exit(self, exc)
