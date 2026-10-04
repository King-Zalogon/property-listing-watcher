"""Bridge the public candidate agency-URL list to the private Site DB.

    python manage.py sync_agencies                 # fetch list, dry-run new candidates (no writes)
    python manage.py sync_agencies --auto-approve  # + persist/enable those that pass add_site gates
    python manage.py sync_agencies --push-new       # propose DB-only URLs back to the public list (PR)

Forward direction reuses the existing `add_site` machinery verbatim (platform
detection, robots.txt, rate limiting, quality gates) — nothing looser. Without
`--auto-approve` it is strictly read-only: a candidate roster surfaced for human
review, never auto-saved.
"""
import time

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from watcher.services import crawl_lock, preflight
from watcher.services.agency_list import (
    PUBLIC_LIST_URL,
    db_site_urls,
    fetch_public_list,
    open_public_list_pr,
)


class Command(BaseCommand):
    help = "Diff the public agency-URL list against the DB; dry-run new candidates."

    def add_arguments(self, parser):
        parser.add_argument(
            "--auto-approve", action="store_true",
            help="For each new candidate, run add_site --auto-approve (same gates); "
                 "persists+enables only those that pass. Writes nothing on gate failure.",
        )
        parser.add_argument(
            "--push-new", action="store_true",
            help="Reverse direction: propose DB URLs missing from the public list via a "
                 "PR against the public repo. Explicit flag required; never silent.",
        )
        parser.add_argument("--list-url", default=None, help="Override the public list URL (tests).")
        parser.add_argument(
            "--delay", type=float, default=None,
            help="Seconds between candidate dry-runs (default: WATCHER REQUEST_DELAY_SECONDS).",
        )

    def handle(self, *args, **opts):
        preflight.require_migrated()
        list_url = opts["list_url"] or PUBLIC_LIST_URL
        try:
            public = fetch_public_list(list_url)
        except Exception as exc:
            raise CommandError(f"Could not fetch the public list ({list_url}): {exc}") from exc
        known = db_site_urls()

        if opts["push_new"]:
            return self._push_new(public, known)
        try:
            # Issue #60: the dry-runs fetch agency sites, so one crawl at a time.
            # add_site re-enters this same lock for each candidate.
            with crawl_lock.hold("sync_agencies"):
                return self._sync_forward(public, known, opts)
        except crawl_lock.CrawlBusy as exc:
            crawl_lock.busy_exit(self, exc)

    # --- forward: public list -> DB (dry-run new candidates) -----------------

    def _sync_forward(self, public, known, opts):
        new = sorted(public - known)
        self.stdout.write(
            f"public list: {len(public)} URL(s) | DB already knows: {len(known)} | "
            f"new candidates: {len(new)}"
        )
        if not new:
            self.stdout.write(self.style.SUCCESS("Nothing new to review."))
            return

        delay = opts["delay"] if opts["delay"] is not None else settings.WATCHER["REQUEST_DELAY_SECONDS"]
        for i, candidate in enumerate(new):
            if i:
                time.sleep(delay)  # space out across sites — never a burst
            self.stdout.write(self.style.MIGRATE_HEADING(f"\n=== {candidate} ==="))
            args = [candidate] + (["--auto-approve"] if opts["auto_approve"] else [])
            try:
                # Reuse add_site verbatim: dry-run (default) or gated auto-approve.
                call_command("add_site", *args, stdout=self.stdout, stderr=self.stderr)
            except Exception as exc:
                # A single bad candidate (DNS failure, timeout, TLS error, etc.)
                # must not take down the rest of the batch -- report and move on.
                self.stdout.write(self.style.ERROR(f"  skipped: {exc}"))

        if not opts["auto_approve"]:
            self.stdout.write(self.style.WARNING(
                "\nDry-run only — nothing written. Run `add_site <url> --save` or "
                "`--auto-approve` for the ones you want to keep."
            ))

    # --- reverse: DB -> public list (propose via PR) -------------------------

    def _push_new(self, public, known):
        db_only = sorted(known - public)
        self.stdout.write(f"DB URLs not yet in the public list: {len(db_only)}")
        for url in db_only:
            self.stdout.write(f"  {url}")
        if not db_only:
            self.stdout.write(self.style.SUCCESS(
                "Public list already contains every DB site — nothing to push."
            ))
            return
        pr_url = open_public_list_pr(db_only)
        if pr_url:
            self.stdout.write(self.style.SUCCESS(f"Opened PR: {pr_url}"))
        else:
            self.stdout.write("No PR opened.")
