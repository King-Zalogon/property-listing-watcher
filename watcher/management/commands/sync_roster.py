"""Triage new public-roster candidates into RosterCandidate rows (Prompt #24).

Wraps the roster_triage service so the in-app "Check for new agencies" button
can call it as a subprocess (same pattern as manual_run/run_watch). Distinct
from `sync_agencies` (Prompt #15), which dry-runs to stdout only — this one
persists results the UI can display and act on.

    python manage.py sync_roster                 # triage new roster URLs (bounded by --limit)
    python manage.py sync_roster --limit 8       # cap candidates processed this run
    python manage.py sync_roster --url https://x --url https://y   # (re)triage a specific set
    python manage.py sync_roster --budget 180    # time-box the run (the in-app button does this)
    python manage.py sync_roster --sweep         # what cycle does by itself: new URLs, then stale verdicts
    python manage.py sync_roster --sweep --dry-run   # list what is due; no agency site is contacted

Never loosens robots.txt / the >=5s throttle — a single shared fetcher spans the
whole run.
"""
from django.core.management.base import BaseCommand, CommandError

from watcher.services import crawl_lock, preflight, roster_sweep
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

        parser.add_argument("--sweep", action="store_true",
                            help="Run the automatic sweep of `cycle` now (its own limits; Issue #423).")
        parser.add_argument("--dry-run", action="store_true",
                            help="With --sweep: list what is due, check nothing.")

    def handle(self, *args, **opts):
        preflight.require_migrated()
        if opts["dry_run"] and not opts["sweep"]:
            raise CommandError("--dry-run only works with --sweep.")
        if opts["sweep"]:
            self._sweep(opts["dry_run"])
            return
        limit = opts["limit"] or None  # 0 -> None (no cap)
        try:
            with crawl_lock.hold("sync_roster"):  # Issue #58: one crawl at a time
                sync_roster(limit=limit, urls=opts.get("url"), stdout=self.stdout,
                            budget_seconds=opts["budget"] or None)
        except crawl_lock.CrawlBusy as exc:
            crawl_lock.busy_exit(self, exc)

    def _sweep(self, dry_run):
        if dry_run:
            roster, error = roster_sweep.read_roster()
            due = roster_sweep.queue(roster)
            for url, why in due:
                self.stdout.write(f"DUE {url} ({why})")
            self.stdout.write(f"{len(due)} site(s) due" + (f"; public roster not read ({error})" if error else ""))
            return
        try:
            with crawl_lock.hold("roster sweep"):
                self.stdout.write(roster_sweep.sweep().line())
        except crawl_lock.CrawlBusy as exc:
            crawl_lock.busy_exit(self, exc)
